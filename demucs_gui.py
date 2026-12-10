"""Small desktop front end for the locally installed Demucs project.

Run from the activated ``demucs`` environment with ``python demucs_gui.py``.
Choose MP3 or WAV for the separated stems.
"""

from __future__ import annotations

import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Union
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


SUPPORTED_AUDIO = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".mp4", ".aac", ".wma"}


class DemucsWindow:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Demucs · Separador de pistas")
        self.root.geometry("720x500")
        self.root.minsize(620, 420)

        self.audio_path = tk.StringVar()
        self.output_path = tk.StringVar(
            value=str(Path.home() / "Music" / "DemucsSalida")
        )
        self.output_format = tk.StringVar(value="WAV")
        self.status = tk.StringVar(value="Elige una canción para comenzar.")
        self.messages: queue.Queue[tuple[str, Union[str, int]]] = queue.Queue()
        from demucs_library import SongLibrary

        self.library = SongLibrary()
        self.library_window = None
        self.selected_library_song: dict[str, str] | None = None
        self.current_audio: Path | None = None

        self._build()
        self.root.after(100, self._poll_messages)

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=20)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer, text="Separador de pistas", font=("Segoe UI", 18, "bold")
        ).pack(anchor="w")
        ttk.Label(
            outer,
            text="Selecciona un archivo y el formato para guardar las pistas separadas.",
        ).pack(anchor="w", pady=(3, 18))

        ttk.Label(outer, text="Canción").pack(anchor="w")
        file_row = ttk.Frame(outer)
        file_row.pack(fill="x", pady=(4, 14))
        ttk.Entry(file_row, textvariable=self.audio_path, state="readonly").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(file_row, text="Elegir archivo…", command=self._choose_audio).pack(
            side="left", padx=(8, 0)
        )

        ttk.Label(outer, text="Carpeta de salida").pack(anchor="w")
        output_row = ttk.Frame(outer)
        output_row.pack(fill="x", pady=(4, 14))
        ttk.Entry(output_row, textvariable=self.output_path).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            output_row, text="Elegir carpeta…", command=self._choose_output
        ).pack(side="left", padx=(8, 0))

        format_row = ttk.Frame(outer)
        format_row.pack(fill="x", pady=(0, 14))
        ttk.Label(format_row, text="Formato de salida").pack(side="left")
        ttk.Combobox(
            format_row,
            textvariable=self.output_format,
            values=("MP3", "WAV"),
            state="readonly",
            width=10,
        ).pack(side="left", padx=(10, 0))

        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=(0, 10))
        self.run_button = ttk.Button(
            controls, text="Separar canción", command=self._perform_selected_action
        )
        self.run_button.pack(side="left")
        ttk.Button(
            controls, text="Abrir carpeta de salida", command=self._open_output
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            controls, text="Biblioteca…", command=self._open_library
        ).pack(side="left", padx=(8, 0))
        self.spinner = ttk.Progressbar(controls, mode="indeterminate", length=180)
        self.spinner.pack(side="right", fill="x", expand=True, padx=(12, 0))

        ttk.Label(outer, textvariable=self.status).pack(anchor="w", pady=(0, 6))
        self.log = tk.Text(outer, height=11, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True)

    def _choose_audio(self) -> None:
        path = filedialog.askopenfilename(
            title="Elige una canción",
            filetypes=[
                ("Archivos de audio y video", "*.mp3 *.wav *.flac *.m4a *.ogg *.mp4 *.aac *.wma"),
                ("Todos los archivos", "*.*"),
            ],
        )
        if path:
            self.audio_path.set(path)
            self.selected_library_song = None
            self.status.set("Canción lista para separar.")
            self._update_primary_action()

    def _choose_output(self) -> None:
        path = filedialog.askdirectory(title="Elige la carpeta de salida")
        if path:
            self.output_path.set(path)

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _start(self) -> None:
        audio = Path(self.audio_path.get())
        output = Path(self.output_path.get())
        if not audio.is_file():
            messagebox.showerror("Falta la canción", "Elige un archivo de audio válido.")
            return
        if audio.suffix.lower() not in SUPPORTED_AUDIO:
            messagebox.showerror("Formato no reconocido", "Elige MP3, WAV, FLAC, M4A, OGG, MP4, AAC o WMA.")
            return
        if not str(output).strip():
            messagebox.showerror("Falta la carpeta", "Elige dónde guardar las pistas.")
            return

        output.mkdir(parents=True, exist_ok=True)
        if (
            self.selected_library_song is None
            or Path(self.selected_library_song.get("source", "")).resolve() != audio.resolve()
        ):
            self.selected_library_song = None
        self.current_audio = audio
        command = [
            sys.executable,
            "-m",
            "demucs.separate",
            "-d",
            "cpu",
            "-o",
            str(output),
            str(audio),
        ]
        if self.output_format.get() == "MP3":
            command.insert(3, "--mp3")
        self.run_button.configure(state="disabled")
        self.spinner.start(12)
        self.status.set("Separando… puede tardar unos minutos.")
        self._append_log(f"Iniciando Demucs… Formato de salida: {self.output_format.get()}.")
        threading.Thread(target=self._run_process, args=(command,), daemon=True).start()

    def _run_process(self, command: list[str]) -> None:
        try:
            process = subprocess.Popen(
                command,
                cwd=Path(__file__).resolve().parent,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            assert process.stdout is not None
            for line in process.stdout:
                cleaned = line.strip()
                if cleaned:
                    self.messages.put(("log", cleaned))
            code = process.wait()
            self.messages.put(("done", code))
        except Exception as exc:  # Keep errors visible in the window.
            self.messages.put(("error", str(exc)))

    def _poll_messages(self) -> None:
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "log":
                    self._append_log(str(value))
                elif kind == "done":
                    self.spinner.stop()
                    self.run_button.configure(state="normal")
                    if value == 0:
                        self.status.set("Separación terminada.")
                        self._register_completed_song()
                        messagebox.showinfo(
                            "Listo", "Las pistas se guardaron en la carpeta de salida."
                        )
                    else:
                        self.status.set("Demucs terminó con un error.")
                        messagebox.showerror(
                            "Error al separar",
                            "Revisa los mensajes de la ventana para ver el detalle.",
                        )
                elif kind == "error":
                    self.spinner.stop()
                    self.run_button.configure(state="normal")
                    self.status.set("No se pudo iniciar Demucs.")
                    self._append_log(f"Error: {value}")
        except queue.Empty:
            pass
        self.root.after(100, self._poll_messages)

    def _open_output(self) -> None:
        path = Path(self.output_path.get())
        path.mkdir(parents=True, exist_ok=True)
        try:
            import os

            os.startfile(str(path))
        except OSError as exc:
            messagebox.showerror("No se pudo abrir", str(exc))

    def _open_mixer_folder(self, folder: Path) -> None:
        try:
            from demucs_mixer import open_mixer

            open_mixer(self.root, folder)
        except ImportError as exc:
            messagebox.showerror(
                "Falta sounddevice",
                "Instálalo en el entorno (demucs) con:\n\n"
                "python -m pip install sounddevice\n\n"
                f"Detalle: {exc}",
            )

    def _open_library(self) -> None:
        if self.library_window is not None:
            try:
                if self.library_window.window.winfo_exists():
                    self.library_window.window.lift()
                    self.library_window.refresh()
                    return
            except tk.TclError:
                pass
        from demucs_library import LibraryWindow

        self.library_window = LibraryWindow(
            self.root,
            self.library,
            self._select_library_song,
        )

    def _select_library_song(self, song: dict[str, str] | None) -> None:
        if song is None:
            self.selected_library_song = None
            self.status.set("No hay una canción seleccionada de la biblioteca.")
            self._update_primary_action()
            return
        self.selected_library_song = song
        source = song.get("source", "")
        self.audio_path.set(source if source and Path(source).is_file() else "")
        stems = Path(song["stems"]) if song.get("stems") else None
        if stems and stems.is_dir() and stems.parent.name.casefold() == "htdemucs":
            self.output_path.set(str(stems.parent.parent))
        self._update_primary_action()

    def _update_primary_action(self) -> None:
        song = self.selected_library_song
        if song is None:
            self.run_button.configure(text="Separar canción", state="normal")
            return

        folder = Path(song["stems"]) if song.get("stems") else None
        has_wav = bool(folder and folder.is_dir() and any(folder.glob("*.wav")))
        has_mp3 = bool(folder and folder.is_dir() and any(folder.glob("*.mp3")))
        source = song.get("source", "")
        has_source = bool(source and Path(source).is_file())
        title = song.get("title", "canción")

        if has_wav:
            self.run_button.configure(text="Abrir mezclador", state="normal")
            self.status.set(f"{title}: lista para escuchar en el mezclador.")
        elif has_source and has_mp3:
            self.run_button.configure(text="Separar en WAV", state="normal")
            self.status.set(f"{title}: solo tiene MP3; se volverá a separar en WAV.")
        elif has_source:
            self.run_button.configure(text="Separar canción", state="normal")
            self.status.set(f"{title}: lista para separar.")
        else:
            self.run_button.configure(text="Sin pistas WAV", state="disabled")
            self.status.set(f"{title}: no hay un original ni pistas WAV para abrir.")

    def _perform_selected_action(self) -> None:
        song = self.selected_library_song
        if song is None:
            self._start()
            return

        folder = Path(song["stems"]) if song.get("stems") else None
        if folder and folder.is_dir() and any(folder.glob("*.wav")):
            self._open_mixer_folder(folder)
            return

        source = song.get("source", "")
        if not source or not Path(source).is_file():
            messagebox.showinfo(
                "No se puede procesar",
                "Esta entrada no tiene archivo original ni pistas WAV.",
            )
            return
        self.audio_path.set(source)
        if folder and folder.is_dir() and any(folder.glob("*.mp3")):
            self.output_format.set("WAV")
        self._start()

    def _register_completed_song(self) -> None:
        if self.current_audio is None:
            return
        model_folder = Path(self.output_path.get()) / "htdemucs"
        stem_folder = model_folder / self.current_audio.stem
        if not stem_folder.is_dir() and model_folder.is_dir():
            candidates = [
                path for path in model_folder.iterdir()
                if path.is_dir() and (any(path.glob("*.wav")) or any(path.glob("*.mp3")))
            ]
            if candidates:
                stem_folder = max(candidates, key=lambda path: path.stat().st_mtime)
        self.library.add_song(
            self.current_audio,
            stem_folder if stem_folder.is_dir() else None,
        )
        self.selected_library_song = next(
            song for song in self.library.songs
            if song.get("source", "").casefold() == str(self.current_audio.resolve()).casefold()
        )
        self._update_primary_action()
        if self.library_window is not None:
            try:
                self.library_window.refresh()
            except tk.TclError:
                pass


if __name__ == "__main__":
    app = tk.Tk()
    DemucsWindow(app)
    app.mainloop()
