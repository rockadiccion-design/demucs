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
        self.output_format = tk.StringVar(value="MP3")
        self.status = tk.StringVar(value="Elige una canción para comenzar.")
        self.messages: queue.Queue[tuple[str, Union[str, int]]] = queue.Queue()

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
            controls, text="Separar canción", command=self._start
        )
        self.run_button.pack(side="left")
        ttk.Button(
            controls, text="Abrir carpeta de salida", command=self._open_output
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            controls, text="Mezclar pistas WAV…", command=self._open_mixer
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            controls, text="Mezclar pistas WAV…", command=self._open_mixer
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

    def _open_mixer(self) -> None:
        folder = filedialog.askdirectory(
            title="Elige la carpeta con las pistas WAV",
            initialdir=self.output_path.get(),
        )
        if folder:
            try:
                from demucs_mixer import open_mixer

                open_mixer(self.root, Path(folder))
            except ImportError as exc:
                messagebox.showerror(
                    "Falta sounddevice",
                    "Instálalo en el entorno (demucs) con:\n\n"
                    "python -m pip install sounddevice\n\n"
                    f"Detalle: {exc}",
                )

    def _open_mixer(self) -> None:
        folder = filedialog.askdirectory(
            title="Elige la carpeta con las pistas WAV",
            initialdir=self.output_path.get(),
        )
        if not folder:
            return
        try:
            from demucs_mixer import open_mixer

            open_mixer(self.root, Path(folder))
        except ImportError as exc:
            messagebox.showerror(
                "Falta el componente de audio",
                "Instala sounddevice desde el entorno demucs con:\n\n"
                "python -m pip install sounddevice\n\n"
                f"Detalle: {exc}",
            )


if __name__ == "__main__":
    app = tk.Tk()
    DemucsWindow(app)
    app.mainloop()
