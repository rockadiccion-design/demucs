"""A basic synchronized WAV stem mixer for the local Demucs desktop UI."""

from __future__ import annotations

import threading
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

import numpy as np
import sounddevice as sd
import soundfile as sf


COLORS = ("#15bdd1", "#ff9f43", "#a58add", "#51b883")


class MixerWindow:
    def __init__(self, parent: tk.Misc, folder: Path) -> None:
        self.folder = folder
        self.lock = threading.Lock()
        self.position = 0
        self.playing = False
        self.closed = False
        self.seeking = False
        self.stream: sd.OutputStream | None = None
        self.canvases: dict[str, tk.Canvas] = {}
        self.mute: dict[str, bool] = {}
        self.solo: dict[str, bool] = {}
        self.gain: dict[str, float] = {}
        self.mute_vars: dict[str, tk.BooleanVar] = {}
        self.solo_vars: dict[str, tk.BooleanVar] = {}

        paths = sorted(folder.glob("*.wav"), key=lambda p: p.name.lower())
        if not paths:
            raise ValueError("No encontré archivos WAV en esa carpeta.")
        self.tracks: dict[str, np.ndarray] = {}
        rates: set[int] = set()
        for path in paths:
            data, rate = sf.read(path, dtype="float32", always_2d=True)
            if data.shape[1] == 1:
                data = np.repeat(data, 2, axis=1)
            elif data.shape[1] > 2:
                data = data[:, :2]
            self.tracks[path.stem] = data
            rates.add(int(rate))
        if len(rates) != 1:
            raise ValueError("Las pistas tienen distintas frecuencias de muestreo.")
        self.sample_rate = rates.pop()
        self.total_frames = min(map(len, self.tracks.values()))
        self.duration = self.total_frames / self.sample_rate

        self.window = tk.Toplevel(parent)
        self.window.title(f"Mezclador · {folder.name}")
        self.window.geometry("1050x590")
        self.window.minsize(760, 450)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self.window.after(100, self._refresh)

    def _build(self) -> None:
        outer = ttk.Frame(self.window, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text=self.folder.name, font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(outer, text="Pistas WAV sincronizadas").pack(anchor="w", pady=(0, 8))

        transport = ttk.Frame(outer)
        transport.pack(fill="x", pady=(0, 12))
        self.play_button = ttk.Button(transport, text="Reproducir", command=self.toggle_play)
        self.play_button.pack(side="left")
        ttk.Button(transport, text="Detener", command=self.stop).pack(side="left", padx=6)
        self.time_label = ttk.Label(transport, text="00:00 / 00:00", width=15)
        self.time_label.pack(side="left", padx=8)
        self.progress = tk.DoubleVar(value=0)
        self.seek_scale = ttk.Scale(
            transport, from_=0, to=self.duration, variable=self.progress, command=self._seek
        )
        self.seek_scale.pack(side="left", fill="x", expand=True)
        self.seek_scale.bind("<ButtonPress-1>", lambda _e: setattr(self, "seeking", True))
        self.seek_scale.bind("<ButtonRelease-1>", lambda _e: setattr(self, "seeking", False))

        for index, name in enumerate(self.tracks):
            self.mute[name] = self.solo[name] = False
            self.gain[name] = 1.0
            row = ttk.Frame(outer, padding=(0, 5))
            row.pack(fill="x")
            row.columnconfigure(4, weight=1)
            ttk.Label(row, text=name.capitalize(), width=11).grid(row=0, column=0, sticky="w")
            self.mute_vars[name] = tk.BooleanVar(value=False)
            self.solo_vars[name] = tk.BooleanVar(value=False)
            ttk.Checkbutton(row, text="M", width=2, variable=self.mute_vars[name],
                            command=lambda n=name: self._toggle("mute", n)).grid(row=0, column=1, padx=2)
            ttk.Checkbutton(row, text="S", width=2, variable=self.solo_vars[name],
                            command=lambda n=name: self._toggle("solo", n)).grid(row=0, column=2, padx=2)
            volume = tk.DoubleVar(value=1.0)
            ttk.Scale(row, from_=0, to=1, variable=volume,
                      command=lambda value, n=name: self._set_gain(n, value),
                      length=110).grid(row=0, column=3, padx=8)
            canvas = tk.Canvas(row, height=68, background="#101820", highlightthickness=0)
            canvas.grid(row=0, column=4, sticky="ew")
            canvas.bind("<Configure>", lambda _e, n=name: self._draw_wave(n))
            self.canvases[name] = canvas
            self._draw_wave(name)

        ttk.Label(outer, text="M silencia · S reproduce solo esa pista · ajusta el volumen con el deslizador.").pack(anchor="w", pady=(10, 0))

    def _draw_wave(self, name: str) -> None:
        canvas = self.canvases.get(name)
        if canvas is None or not canvas.winfo_exists():
            return
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 3 or height < 3:
            return
        canvas.delete("wave")
        canvas.delete("playhead")
        data = self.tracks[name]
        bins = min(width // 2, 1800)
        edges = np.linspace(0, len(data), bins + 1, dtype=np.int64)
        peaks = [float(np.max(np.abs(data[a:b]))) if b > a else 0.0
                 for a, b in zip(edges[:-1], edges[1:])]
        mid = height / 2
        color = COLORS[list(self.tracks).index(name) % len(COLORS)]
        for i, peak in enumerate(peaks):
            x = i * width / bins
            amp = max(1.0, peak * height * 0.46)
            canvas.create_line(x, mid - amp, x, mid + amp, fill=color, tags="wave")
        self._draw_playhead(name)

    def _draw_playhead(self, name: str) -> None:
        canvas = self.canvases.get(name)
        if canvas is None or not canvas.winfo_exists():
            return
        with self.lock:
            position = self.position
        x = canvas.winfo_width() * position / max(1, self.total_frames)
        canvas.delete("playhead")
        canvas.create_line(x, 0, x, canvas.winfo_height(), fill="white", width=2, tags="playhead")

    def _audio_callback(self, outdata: np.ndarray, frames: int, _time, _status) -> None:
        outdata.fill(0)
        with self.lock:
            if not self.playing:
                return
            start = self.position
            end = min(start + frames, self.total_frames)
            self.position = end
            mute, solo, gain = self.mute.copy(), self.solo.copy(), self.gain.copy()
            if end >= self.total_frames:
                self.playing = False
        if end <= start:
            return
        any_solo = any(solo.values())
        mix = np.zeros((end - start, 2), dtype=np.float32)
        for name, data in self.tracks.items():
            if mute[name] or (any_solo and not solo[name]):
                continue
            mix += data[start:end] * gain[name]
        outdata[:end - start] = np.clip(mix, -1.0, 1.0)

    def toggle_play(self) -> None:
        try:
            if self.stream is None:
                self.stream = sd.OutputStream(samplerate=self.sample_rate, channels=2,
                                              dtype="float32", callback=self._audio_callback)
                self.stream.start()
            with self.lock:
                if self.position >= self.total_frames:
                    self.position = 0
                self.playing = not self.playing
        except Exception as exc:
            messagebox.showerror("No se pudo reproducir", str(exc), parent=self.window)

    def stop(self) -> None:
        with self.lock:
            self.playing, self.position = False, 0

    def _seek(self, value: str) -> None:
        with self.lock:
            self.position = min(self.total_frames, max(0, int(float(value) * self.sample_rate)))

    def _toggle(self, control: str, name: str) -> None:
        with self.lock:
            values = self.mute if control == "mute" else self.solo
            vars_by_control = self.mute_vars if control == "mute" else self.solo_vars
            values[name] = vars_by_control[name].get()

    def _set_gain(self, name: str, value: str) -> None:
        with self.lock:
            self.gain[name] = float(value)

    def _refresh(self) -> None:
        if self.closed:
            return
        with self.lock:
            position, playing = self.position, self.playing
        seconds = position / self.sample_rate
        if not self.seeking:
            self.progress.set(seconds)
        self.time_label.configure(text=f"{self._time(seconds)} / {self._time(self.duration)}")
        self.play_button.configure(text="Pausar" if playing else "Reproducir")
        for name in self.canvases:
            self._draw_playhead(name)
        self.window.after(100, self._refresh)

    @staticmethod
    def _time(seconds: float) -> str:
        value = int(seconds)
        return f"{value // 60:02d}:{value % 60:02d}"

    def close(self) -> None:
        self.closed = True
        if self.stream is not None:
            self.stream.close()
        self.window.destroy()


def open_mixer(parent: tk.Misc, folder: Path) -> None:
    try:
        MixerWindow(parent, folder)
    except Exception as exc:
        messagebox.showerror("No se pudo abrir el mezclador", str(exc), parent=parent)
