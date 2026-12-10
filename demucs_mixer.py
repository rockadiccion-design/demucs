"""A basic synchronized WAV stem mixer for the local Demucs desktop UI."""

from __future__ import annotations

import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
import sounddevice as sd
import soundfile as sf


COLORS = ("#15bdd1", "#ff9f43", "#a58add", "#51b883")


class MixerWindow:
    def __init__(
        self,
        parent: tk.Misc,
        folder: Path,
        *,
        embedded: bool = False,
        on_close=None,
    ) -> None:
        self.folder = folder
        self.embedded = embedded
        self.on_close = on_close
        self.lock = threading.Lock()
        self.position = 0
        self.playing = False
        self.closed = False
        self.seeking = False
        self.exporting = False
        self.countin_enabled = False
        self.countin_complete = False
        self.countin_elapsed = 0
        self.countin_remaining = 0
        self.bpm = 120
        self.beats_per_bar = 4
        self.stream: sd.OutputStream | None = None
        self.canvases: dict[str, tk.Canvas] = {}
        self.mute: dict[str, bool] = {}
        self.solo: dict[str, bool] = {}
        self.gain: dict[str, float] = {}
        self.gain_vars: dict[str, tk.DoubleVar] = {}
        self.gain_text_vars: dict[str, tk.StringVar] = {}
        self.mute_vars: dict[str, tk.BooleanVar] = {}
        self.solo_vars: dict[str, tk.BooleanVar] = {}
        self.export_messages: queue.Queue[tuple[str, str, float | None]] = queue.Queue()
        self.bpm_suggestions: queue.Queue[int | None] = queue.Queue()
        self.export_status = tk.StringVar(value="")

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
        self.beat_offset_frames = self._estimate_leadin_offset()
        self.beat_frames = round(self.sample_rate * 60 / self.bpm)
        self.countin_total_frames = self.beat_frames * self.beats_per_bar
        self.countin_preroll_frames = max(1, self.countin_total_frames - self.beat_offset_frames)
        click_duration = max(1, int(self.sample_rate * 0.07))
        click_time = np.arange(click_duration, dtype=np.float32) / self.sample_rate
        decay = np.exp(-click_time * 55)
        self.accent_click = (np.sin(2 * np.pi * 1320 * click_time) * decay * 0.55).astype(np.float32)
        self.regular_click = (np.sin(2 * np.pi * 880 * click_time) * decay * 0.42).astype(np.float32)

        if embedded:
            self.window = parent
        else:
            self.window = tk.Toplevel(parent)
            self.window.title(f"Mezclador · {folder.name}")
            self.window.geometry("1050x620")
            self.window.minsize(760, 450)
            self.window.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self.window.after(100, self._refresh)
        threading.Thread(target=self._estimate_bpm_worker, daemon=True).start()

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

        countin_row = ttk.Frame(outer)
        countin_row.pack(fill="x", pady=(0, 8))
        self.countin_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            countin_row,
            text="Conteo inicial",
            variable=self.countin_var,
            command=self._toggle_countin,
        ).pack(side="left")
        ttk.Label(countin_row, text="Tempo").pack(side="left", padx=(14, 4))
        self.bpm_var = tk.StringVar(value="120")
        bpm_entry = ttk.Spinbox(
            countin_row, from_=40, to=240, increment=1, width=5,
            textvariable=self.bpm_var, command=self._commit_countin_settings,
        )
        bpm_entry.pack(side="left")
        bpm_entry.bind("<Return>", lambda _event: self._commit_countin_settings())
        bpm_entry.bind("<FocusOut>", lambda _event: self._commit_countin_settings())
        ttk.Label(countin_row, text="BPM").pack(side="left", padx=(3, 12))
        ttk.Label(countin_row, text="Pulsos por compás").pack(side="left", padx=(0, 4))
        self.beats_var = tk.StringVar(value="4")
        beats_entry = ttk.Spinbox(
            countin_row, from_=1, to=12, increment=1, width=4,
            textvariable=self.beats_var, command=self._commit_countin_settings,
        )
        beats_entry.pack(side="left")
        bpm_row = ttk.Frame(outer)
        bpm_row.pack(fill="x", pady=(0, 8))
        self.bpm_suggestion_var = tk.StringVar(value="BPM estimado: calculando…")
        ttk.Label(bpm_row, textvariable=self.bpm_suggestion_var).pack(side="left")
        self.use_bpm_button = ttk.Button(
            bpm_row, text="Usar sugerencia", command=self._use_bpm_suggestion, state="disabled"
        )
        self.use_bpm_button.pack(side="left")

        for index, name in enumerate(self.tracks):
            self.mute[name] = self.solo[name] = False
            self.gain[name] = 1.0
            row = ttk.Frame(outer, padding=(0, 5))
            row.pack(fill="x")
            row.columnconfigure(6, weight=1)
            ttk.Label(row, text=name.capitalize(), width=8).grid(row=0, column=0, sticky="w")
            self.mute_vars[name] = tk.BooleanVar(value=False)
            self.solo_vars[name] = tk.BooleanVar(value=False)
            ttk.Checkbutton(row, text="M", width=2, variable=self.mute_vars[name],
                            command=lambda n=name: self._toggle("mute", n)).grid(row=0, column=1, padx=0)
            ttk.Checkbutton(row, text="S", width=2, variable=self.solo_vars[name],
                            command=lambda n=name: self._toggle("solo", n)).grid(row=0, column=2, padx=0)
            volume = tk.DoubleVar(value=100)
            self.gain_vars[name] = volume
            volume_text = tk.StringVar(value="100")
            self.gain_text_vars[name] = volume_text
            ttk.Scale(row, from_=0, to=100, variable=volume,
                      command=lambda value, n=name: self._set_gain(n, value),
                      length=82).grid(row=0, column=3, padx=4)
            volume_entry = ttk.Spinbox(
                row,
                from_=0,
                to=100,
                increment=1,
                width=4,
                textvariable=volume_text,
                command=lambda n=name: self._commit_gain(n),
            )
            volume_entry.grid(row=0, column=4, padx=(0, 2))
            volume_entry.bind("<Return>", lambda _event, n=name: self._commit_gain(n))
            volume_entry.bind("<FocusOut>", lambda _event, n=name: self._commit_gain(n))
            ttk.Label(row, text="%").grid(row=0, column=5, sticky="w")
            canvas = tk.Canvas(row, height=68, background="#101820", highlightthickness=0)
            canvas.grid(row=0, column=6, sticky="ew")
            canvas.bind("<Configure>", lambda _e, n=name: self._draw_wave(n))
            self.canvases[name] = canvas
            self._draw_wave(name)

        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=(10, 0))
        ttk.Label(actions, text="M silencia · S reproduce solo esa pista.").pack(side="left")
        self.reset_button = ttk.Button(actions, text="Restablecer", command=self.reset_mix)
        self.reset_button.pack(side="right", padx=(6, 0))
        self.export_button = ttk.Button(actions, text="Exportar mezcla WAV…", command=self.export_mix)
        self.export_button.pack(side="right")
        if self.embedded:
            ttk.Button(actions, text="Cerrar mezclador", command=self.close).pack(
                side="right", padx=(0, 6)
            )
        ttk.Label(outer, textvariable=self.export_status).pack(anchor="w", pady=(5, 0))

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
            countin_frames = min(frames, self.countin_remaining)
            countin_start = self.countin_elapsed
            self.countin_elapsed += countin_frames
            self.countin_remaining -= countin_frames
            if countin_frames and self.countin_remaining == 0:
                self.countin_complete = True
            beat_frames = self.beat_frames
            beats_per_bar = self.beats_per_bar
            song_frames_requested = frames - countin_frames
            start = self.position
            end = min(start + song_frames_requested, self.total_frames)
            song_frames = end - start
            self.position = end
            mute, solo, gain = self.mute.copy(), self.solo.copy(), self.gain.copy()
            if end >= self.total_frames:
                if song_frames_requested > 0:
                    self.playing = False
        if countin_frames:
            outdata[:countin_frames] = self._countin_audio(
                countin_start, countin_frames, beat_frames, beats_per_bar
            )
        if song_frames <= 0:
            return
        mix = self._mix_block(start, end, mute, solo, gain)
        outdata[countin_frames:countin_frames + song_frames] = np.clip(mix, -1.0, 1.0)

    def _countin_audio(
        self,
        start_frame: int,
        frame_count: int,
        beat_frames: int,
        beats_per_bar: int,
    ) -> np.ndarray:
        return self._render_countin(start_frame, frame_count, beat_frames, beats_per_bar)

    def _render_countin(
        self,
        start_frame: int,
        frame_count: int,
        beat_frames: int,
        beats_per_bar: int,
    ) -> np.ndarray:
        block = np.zeros((frame_count, 2), dtype=np.float32)
        block_end = start_frame + frame_count
        first_beat = max(0, (start_frame - len(self.accent_click)) // beat_frames)
        last_beat = (block_end - 1) // beat_frames
        for beat in range(first_beat, last_beat + 1):
            click_start = beat * beat_frames
            dest_start = max(0, click_start - start_frame)
            src_start = max(0, start_frame - click_start)
            count = min(len(self.accent_click) - src_start, frame_count - dest_start)
            if count <= 0 or beat >= beats_per_bar:
                continue
            click = self.accent_click if beat == 0 else self.regular_click
            block[dest_start:dest_start + count] += click[src_start:src_start + count, None]
        return block

    def _estimate_leadin_offset(self) -> int:
        """Find a short leading quiet section so the first click meets the first sound."""
        hop = max(1, round(self.sample_rate / 100))
        frame_count = min(300, self.total_frames // hop)
        if frame_count <= 0:
            return 0
        energy = np.zeros(frame_count, dtype=np.float64)
        for data in self.tracks.values():
            blocks = data[:frame_count * hop].reshape(frame_count, hop, -1)
            energy += np.mean(np.square(blocks), axis=(1, 2))
        rms = np.sqrt(energy)
        peak = float(np.max(rms))
        if peak <= 1e-6:
            return 0
        threshold = max(1e-6, peak * 0.03)
        active = np.flatnonzero(rms >= threshold)
        if not len(active):
            return 0
        # Limit automatic compensation to a short technical lead-in, not a musical intro.
        return min(int(active[0] * hop), round(self.sample_rate * 0.5))

    def _estimate_bpm_worker(self) -> None:
        """Estimate a practical starting pulse for the count-in."""
        try:
            bpm = self._estimate_bpm()
        except Exception:
            bpm = None
        self.bpm_suggestions.put(bpm)

    def _estimate_bpm(self) -> int | None:
        sample_hop = max(1, round(self.sample_rate / 100))
        envelope_rate = self.sample_rate / sample_hop
        drum_tracks = [
            data for name, data in self.tracks.items()
            if "drum" in name.lower() or "percussion" in name.lower()
        ]
        candidates = drum_tracks or list(self.tracks.values())
        envelopes: list[np.ndarray] = []
        for data in candidates:
            frame_count = len(data) // sample_hop
            if frame_count < 100:
                continue
            rms = np.empty(frame_count, dtype=np.float32)
            frames_per_chunk = 5000
            for first in range(0, frame_count, frames_per_chunk):
                last = min(first + frames_per_chunk, frame_count)
                blocks = data[first * sample_hop:last * sample_hop].reshape(
                    last - first, sample_hop, -1
                )
                rms[first:last] = np.sqrt(np.mean(np.square(blocks), axis=(1, 2)))
            envelopes.append(rms)
        if not envelopes:
            return None

        envelope = np.mean(np.stack(envelopes), axis=0)
        envelope = np.log1p(envelope * 10)
        onset = np.maximum(0, np.diff(envelope, prepend=envelope[0]))
        if len(onset) >= 3:
            onset = np.convolve(onset, np.array([0.25, 0.5, 0.25]), mode="same")
        onset -= np.mean(onset)
        if not np.any(onset):
            return None

        fft_size = 1 << (2 * len(onset) - 1).bit_length()
        spectrum = np.fft.rfft(onset, n=fft_size)
        autocorrelation = np.fft.irfft(spectrum * np.conjugate(spectrum), n=fft_size)[:len(onset)]
        min_lag = max(1, round(60 * envelope_rate / 240))
        max_lag = min(len(autocorrelation) - 1, round(60 * envelope_rate / 40))
        if max_lag <= min_lag:
            return None
        lag = min_lag + int(np.argmax(autocorrelation[min_lag:max_lag + 1]))
        refined_lag = float(lag)
        if min_lag < lag < max_lag:
            left, center, right = autocorrelation[lag - 1:lag + 2]
            denominator = left - 2 * center + right
            if denominator:
                refined_lag += float(np.clip(0.5 * (left - right) / denominator, -0.5, 0.5))
        detected_bpm = max(40, min(240, round(60 * envelope_rate / refined_lag)))

        # Prefer the slower pulse as a practical count-in starting point.
        if detected_bpm > 120:
            return max(40, round(detected_bpm / 2))
        return detected_bpm

    def _use_bpm_suggestion(self) -> None:
        bpm = getattr(self, "estimated_bpm", None)
        if bpm is None:
            return
        self.bpm_var.set(str(bpm))
        self._commit_countin_settings()

    def _mix_block(
        self,
        start: int,
        end: int,
        mute: dict[str, bool],
        solo: dict[str, bool],
        gain: dict[str, float],
    ) -> np.ndarray:
        mix = np.zeros((end - start, 2), dtype=np.float32)
        any_solo = any(solo.values())
        for name, data in self.tracks.items():
            if mute[name] or (any_solo and not solo[name]):
                continue
            mix += data[start:end] * gain[name]
        return mix

    def reset_mix(self) -> None:
        for name, variable in self.gain_vars.items():
            variable.set(100)
            self.gain_text_vars[name].set("100")
        for variable in self.mute_vars.values():
            variable.set(False)
        for variable in self.solo_vars.values():
            variable.set(False)
        with self.lock:
            for name in self.tracks:
                self.gain[name] = 1.0
                self.mute[name] = False
                self.solo[name] = False
        self.export_status.set("Volúmenes restablecidos al 100 %; M y S desactivados.")

    def export_mix(self) -> None:
        output = filedialog.asksaveasfilename(
            parent=self.window,
            title="Guardar mezcla WAV",
            initialdir=str(self.folder),
            initialfile=f"mezcla_{self.folder.name}.wav",
            defaultextension=".wav",
            filetypes=[("Audio WAV", "*.wav")],
        )
        if not output:
            return
        with self.lock:
            settings = (
                self.mute.copy(), self.solo.copy(), self.gain.copy(),
                self.countin_var.get(), self.bpm, self.beats_per_bar,
            )
        self.exporting = True
        self.export_button.configure(state="disabled")
        self.export_status.set("Preparando la mezcla y evitando saturación…")
        threading.Thread(
            target=self._write_mix,
            args=(Path(output), *settings),
            daemon=True,
        ).start()

    def _write_mix(
        self,
        output: Path,
        mute: dict[str, bool],
        solo: dict[str, bool],
        gain: dict[str, float],
        countin_enabled: bool,
        bpm: int,
        beats_per_bar: int,
    ) -> None:
        try:
            block_size = 65536
            beat_frames = round(self.sample_rate * 60 / bpm)
            countin_frames = (
                max(1, beat_frames * beats_per_bar - self.beat_offset_frames)
                if countin_enabled else 0
            )
            peak = 0.0
            if countin_frames:
                for start in range(0, countin_frames, block_size):
                    end = min(start + block_size, countin_frames)
                    block = self._render_countin(start, end - start, beat_frames, beats_per_bar)
                    if block.size:
                        peak = max(peak, float(np.max(np.abs(block))))
            for start in range(0, self.total_frames, block_size):
                end = min(start + block_size, self.total_frames)
                block = self._mix_block(start, end, mute, solo, gain)
                if block.size:
                    peak = max(peak, float(np.max(np.abs(block))))
            # Only attenuate if needed; never boost the mix above the chosen track levels.
            master_gain = min(1.0, 0.98 / peak) if peak > 0 else 1.0
            with sf.SoundFile(
                output,
                mode="w",
                samplerate=self.sample_rate,
                channels=2,
                subtype="PCM_24",
            ) as wav_file:
                for start in range(0, countin_frames, block_size):
                    end = min(start + block_size, countin_frames)
                    click = self._render_countin(start, end - start, beat_frames, beats_per_bar)
                    wav_file.write(click * master_gain)
                for start in range(0, self.total_frames, block_size):
                    end = min(start + block_size, self.total_frames)
                    block = self._mix_block(start, end, mute, solo, gain)
                    wav_file.write(block * master_gain)
            self.export_messages.put(("done", str(output), master_gain))
        except Exception as exc:
            self.export_messages.put(("error", str(exc), None))

    def toggle_play(self) -> None:
        try:
            if self.stream is None:
                self.stream = sd.OutputStream(samplerate=self.sample_rate, channels=2,
                                              dtype="float32", callback=self._audio_callback)
                self.stream.start()
            with self.lock:
                if self.position >= self.total_frames:
                    self.position = 0
                    self.countin_complete = False
                if not self.playing and self.countin_enabled and not self.countin_complete:
                    if self.countin_remaining <= 0:
                        self.countin_elapsed = 0
                        self.countin_remaining = self.countin_preroll_frames
                self.playing = not self.playing
        except Exception as exc:
            messagebox.showerror("No se pudo reproducir", str(exc), parent=self.window)

    def stop(self) -> None:
        with self.lock:
            self.playing, self.position = False, 0
            self.countin_complete = False
            self.countin_elapsed = self.countin_remaining = 0

    def _toggle_countin(self) -> None:
        enabled = self.countin_var.get()
        with self.lock:
            self.countin_enabled = enabled
            if not enabled:
                self.countin_remaining = 0
                self.countin_elapsed = 0
                self.countin_complete = True
            elif self.position == 0 and not self.playing:
                self.countin_complete = False

    def _commit_countin_settings(self) -> None:
        try:
            bpm = max(40, min(240, int(self.bpm_var.get())))
        except (ValueError, tk.TclError):
            bpm = self.bpm
        try:
            beats = max(1, min(12, int(self.beats_var.get())))
        except (ValueError, tk.TclError):
            beats = self.beats_per_bar
        self.bpm_var.set(str(bpm))
        self.beats_var.set(str(beats))
        with self.lock:
            self.bpm = bpm
            self.beats_per_bar = beats
            self.beat_frames = round(self.sample_rate * 60 / bpm)
            self.countin_total_frames = self.beat_frames * beats
            self.countin_preroll_frames = max(
                1, self.countin_total_frames - self.beat_offset_frames
            )
            if self.countin_remaining > 0:
                self.countin_elapsed = 0
                self.countin_remaining = self.countin_preroll_frames

    def _seek(self, value: str) -> None:
        with self.lock:
            self.position = min(self.total_frames, max(0, int(float(value) * self.sample_rate)))
            if self.position > 0:
                self.countin_complete = True
                self.countin_elapsed = self.countin_remaining = 0
            elif not self.playing:
                self.countin_complete = False
                self.countin_elapsed = self.countin_remaining = 0

    def _toggle(self, control: str, name: str) -> None:
        with self.lock:
            values = self.mute if control == "mute" else self.solo
            vars_by_control = self.mute_vars if control == "mute" else self.solo_vars
            values[name] = vars_by_control[name].get()

    def _set_gain(self, name: str, value: str | float) -> None:
        percent = max(0, min(100, int(round(float(value)))))
        self.gain_vars[name].set(percent)
        self.gain_text_vars[name].set(str(percent))
        with self.lock:
            self.gain[name] = percent / 100.0

    def _commit_gain(self, name: str) -> None:
        try:
            value = float(self.gain_text_vars[name].get().strip())
        except ValueError:
            value = self.gain[name] * 100
        self._set_gain(name, value)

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
        try:
            bpm = self.bpm_suggestions.get_nowait()
            self.estimated_bpm = bpm
            if bpm is None:
                self.bpm_suggestion_var.set("BPM estimado: sin sugerencia clara")
                self.use_bpm_button.configure(state="disabled")
            else:
                self.bpm_suggestion_var.set(f"BPM sugerido: ~{bpm} (aprox.)")
                self.use_bpm_button.configure(state="normal")
        except queue.Empty:
            pass
        try:
            kind, value, master_gain = self.export_messages.get_nowait()
            self.exporting = False
            self.export_button.configure(state="normal")
            if kind == "done":
                if master_gain is not None and master_gain < 1.0:
                    self.export_status.set("Mezcla guardada con reducción automática de picos.")
                else:
                    self.export_status.set("Mezcla guardada sin aumentar los niveles.")
                messagebox.showinfo("Mezcla exportada", f"Se guardó el WAV en:\n{value}", parent=self.window)
            else:
                self.export_status.set("No se pudo exportar la mezcla.")
                messagebox.showerror("Error al exportar", value, parent=self.window)
        except queue.Empty:
            pass
        self.window.after(100, self._refresh)

    @staticmethod
    def _time(seconds: float) -> str:
        value = int(seconds)
        return f"{value // 60:02d}:{value % 60:02d}"

    def close(self) -> None:
        if self.exporting:
            messagebox.showinfo("Exportación en curso", "Espera a que termine de guardarse la mezcla.", parent=self.window)
            return
        self.closed = True
        if self.stream is not None:
            self.stream.close()
        if self.embedded:
            for child in self.window.winfo_children():
                child.destroy()
            if self.on_close is not None:
                self.on_close()
        else:
            self.window.destroy()


def open_mixer(parent: tk.Misc, folder: Path, *, embedded: bool = False, on_close=None):
    try:
        return MixerWindow(parent, folder, embedded=embedded, on_close=on_close)
    except Exception as exc:
        messagebox.showerror("No se pudo abrir el mezclador", str(exc), parent=parent)
        return None
