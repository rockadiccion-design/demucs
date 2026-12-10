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
        self.root.geometry("1600x800")
        self.root.minsize(1100, 650)
        self.root.protocol("WM_DELETE_WINDOW", self._close_app)

        self.audio_path = tk.StringVar()
        self.output_path = tk.StringVar(
            value=str(Path.home() / "Music" / "DemucsSalida")
        )
        self.output_format = tk.StringVar(value="WAV")
        self.status = tk.StringVar(value="Elige una canción para comenzar.")
        self.messages: queue.Queue[tuple[str, Union[str, int]]] = queue.Queue()
        from demucs_library import SongLibrary

        self.library = SongLibrary()
        self.selected_library_song: dict[str, str] | None = None
        self.current_audio: Path | None = None
        self.mixer = None

        self._build()
        self.root.after(100, self._poll_messages)

    def _build(self) -> None:
        app_frame = ttk.Frame(self.root)
        app_frame.pack(fill="both", expand=True)
        view_bar = ttk.Frame(app_frame, padding=(10, 6))
        view_bar.pack(fill="x")
        ttk.Label(view_bar, text="Paneles:").pack(side="left", padx=(0, 6))
        self.show_separator = True
        self.show_mixer = True
        self.separator_toggle = ttk.Button(
            view_bar, text="Ocultar separador", command=self._toggle_separator_panel
        )
        self.separator_toggle.pack(side="left", padx=(0, 4))
        self.mixer_toggle = ttk.Button(
            view_bar, text="Ocultar mezclador", command=self._toggle_mixer_panel
        )
        self.mixer_toggle.pack(side="left")

        self.panes = tk.PanedWindow(
            app_frame,
            orient="horizontal",
            sashwidth=4,
            sashrelief="raised",
            sashpad=1,
            handlesize=8,
            handlepad=0,
            showhandle=True,
            cursor="arrow",
            background="#8d99a6",
            bd=0,
        )
        self.panes.pack(fill="both", expand=True)
        self.panes.bind("<Motion>", self._update_sash_cursor)
        self.panes.bind("<Leave>", lambda _event: self.panes.configure(cursor="arrow"))
        self.separator_panel = ttk.Frame(self.panes, padding=14, width=630)
        self.mixer_host = ttk.Frame(self.panes, padding=8, width=970)
        self.panes.add(self.separator_panel, minsize=430, stretch="always")
        self.panes.add(self.mixer_host, minsize=500, stretch="always")
        self.saved_sash = 630
        self._last_visible_panes = (True, True)
        self.root.after(100, self._restore_sash)
        outer = self.separator_panel
        self.mixer_placeholder = ttk.Label(
            self.mixer_host,
            text="El mezclador aparecerá aquí al abrir una canción de la biblioteca.",
            anchor="center",
            justify="center",
        )
        self.mixer_placeholder.pack(fill="both", expand=True)

        ttk.Label(
            outer, text="Separador de pistas", font=("Segoe UI", 18, "bold")
        ).pack(anchor="w")
        ttk.Label(
            outer,
            text="Elige una canción de la biblioteca o añade una nueva para separar.",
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
        self.spinner = ttk.Progressbar(controls, mode="indeterminate", length=180)
        self.spinner.pack(side="right", fill="x", expand=True, padx=(12, 0))

        library_frame = ttk.LabelFrame(outer, text="Biblioteca", padding=8)
        library_frame.pack(fill="both", expand=True, pady=(0, 8))
        ttk.Label(library_frame, text="Un clic selecciona; doble clic abre el mezclador o empieza la separación.").pack(
            anchor="w", pady=(0, 6)
        )
        table_frame = ttk.Frame(library_frame)
        table_frame.pack(fill="both", expand=True)
        self.library_table = ttk.Treeview(
            table_frame, columns=("state", "title"), show="headings", selectmode="extended", height=7
        )
        self.library_table.heading("state", text="Estado")
        self.library_table.heading("title", text="Canción")
        self.library_table.column("state", width=125, stretch=False)
        self.library_table.column("title", width=500)
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.library_table.yview)
        self.library_table.configure(yscrollcommand=scrollbar.set)
        self.library_table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.library_table.bind("<<TreeviewSelect>>", self._on_library_select)
        self.library_table.bind("<Double-1>", self._on_library_double_click)
        self.library_table.bind("<Delete>", lambda _event: self._remove_library_selected())
        self.library_table.bind("<Control-a>", self._select_all_library)

        library_buttons = ttk.Frame(library_frame)
        library_buttons.pack(fill="x", pady=(7, 0))
        ttk.Button(library_buttons, text="Añadir canción…", command=self._add_library_song).pack(side="left")
        ttk.Button(library_buttons, text="Añadir carpeta de stems…", command=self._add_library_folder).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(library_buttons, text="Quitar seleccionadas", command=self._remove_library_selected).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(library_buttons, text="Limpiar selección", command=self._clear_library_selection).pack(
            side="right"
        )

        ttk.Label(outer, textvariable=self.status).pack(anchor="w", pady=(0, 6))
        self.log = tk.Text(outer, height=5, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True)
        self._refresh_library()
        self.run_button.configure(state="disabled")

    def _toggle_separator_panel(self) -> None:
        self.show_separator = not self.show_separator
        self._toggle_panels()

    def _toggle_mixer_panel(self) -> None:
        self.show_mixer = not self.show_mixer
        self._toggle_panels()

    def _toggle_panels(self) -> None:
        # Save the sash before applying the new visibility state. The toggle
        # handlers have already changed the booleans by the time we get here.
        if all(self._last_visible_panes):
            try:
                self.saved_sash = self.panes.sash_coord(0)[0]
            except tk.TclError:
                pass
        self.panes.paneconfigure(self.separator_panel, hide=not self.show_separator)
        self.panes.paneconfigure(self.mixer_host, hide=not self.show_mixer)
        self._last_visible_panes = (self.show_separator, self.show_mixer)

        self.separator_toggle.configure(
            text="Ocultar separador" if self.show_separator else "Mostrar separador"
        )
        self.mixer_toggle.configure(
            text="Ocultar mezclador" if self.show_mixer else "Mostrar mezclador"
        )
        if self.show_separator and self.show_mixer:
            self.root.after(50, self._restore_sash)

    def _restore_sash(self) -> None:
        if self.show_separator and self.show_mixer:
            try:
                self.panes.sash_place(0, self.saved_sash, 0)
            except tk.TclError:
                pass

    def _update_sash_cursor(self, event) -> None:
        try:
            hit = self.panes.identify(event.x, event.y)
            if isinstance(hit, (tuple, list)):
                element = str(hit[-1]) if hit else ""
            else:
                parts = str(hit).split()
                element = parts[-1] if parts else ""
            over_sash = element in {"sash", "handle"}
            self.panes.configure(cursor="sb_h_double_arrow" if over_sash else "arrow")
        except tk.TclError:
            self.panes.configure(cursor="arrow")

    def _add_library_song(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Añade una canción a la biblioteca",
            filetypes=[
                ("Archivos de audio y video", "*.mp3 *.wav *.flac *.m4a *.ogg *.mp4 *.aac *.wma"),
                ("Todos los archivos", "*.*"),
            ],
        )
        if path:
            self.library.add_song(path)
            self._refresh_library(select_song=self._find_library_song(source=path))

    def _add_library_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self.root, title="Elige una carpeta con stems WAV")
        if not folder:
            return
        stem_folders = sorted({path.parent for path in Path(folder).rglob("*.wav")})
        if not stem_folders:
            messagebox.showerror("No hay stems WAV", "No encontré pistas WAV en esa carpeta.", parent=self.root)
            return
        for stem_folder in stem_folders:
            self.library.add_stems(stem_folder)
        self._refresh_library(select_song=self._find_library_song(stems=stem_folders[-1]))

    def _find_library_song(
        self, source: str | Path | None = None, stems: str | Path | None = None
    ) -> dict[str, str] | None:
        source_key = str(Path(source).resolve()).casefold() if source else ""
        stems_key = str(Path(stems).resolve()).casefold() if stems else ""
        for song in self.library.songs:
            if source_key and song.get("source", "").casefold() == source_key:
                return song
            if stems_key and song.get("stems", "").casefold() == stems_key:
                return song
        return None

    def _refresh_library(self, select_song: dict[str, str] | None = None) -> None:
        self.library_table.delete(*self.library_table.get_children())
        selected_id = None
        for index, song in enumerate(self.library.songs):
            folder = Path(song.get("stems", "")) if song.get("stems") else None
            has_wav = bool(folder and folder.is_dir() and any(folder.glob("*.wav")))
            has_mp3 = bool(folder and folder.is_dir() and any(folder.glob("*.mp3")))
            state = "Lista (WAV)" if has_wav else "Solo MP3" if has_mp3 else "Por separar"
            title = song.get("title") or Path(song.get("source", "Canción")).stem
            self.library_table.insert("", "end", iid=str(index), values=(state, title))
            if song is select_song:
                selected_id = str(index)
        if selected_id is not None:
            self.library_table.selection_set(selected_id)
            self.library_table.focus(selected_id)
            self.library_table.see(selected_id)
            self._select_library_song(self.library.songs[int(selected_id)])

    def _on_library_select(self, _event=None) -> None:
        selection = self.library_table.selection()
        if selection:
            self._select_library_song(self.library.songs[int(selection[0])])

    def _on_library_double_click(self, event) -> None:
        if str(self.run_button.cget("state")) == "disabled":
            return
        row = self.library_table.identify_row(event.y)
        if not row:
            return
        self.library_table.selection_set(row)
        self._select_library_song(self.library.songs[int(row)])
        self._perform_selected_action()

    def _select_all_library(self, _event=None):
        self.library_table.selection_set(self.library_table.get_children())
        return "break"

    def _remove_library_selected(self) -> None:
        selected = self.library_table.selection()
        if not selected:
            messagebox.showinfo("Elige canciones", "Selecciona una o varias filas para quitarlas.", parent=self.root)
            return
        if not messagebox.askyesno(
            "Quitar de la biblioteca",
            f"¿Quitar {len(selected)} entrada(s)? Los archivos permanecerán en sus carpetas.",
            parent=self.root,
        ):
            return
        for index in sorted((int(item) for item in selected), reverse=True):
            del self.library.songs[index]
        self.library.save()
        self._clear_library_selection()
        self._refresh_library()

    def _clear_library_selection(self) -> None:
        self.library_table.selection_remove(self.library_table.selection())
        self.selected_library_song = None
        self.audio_path.set("")
        self._update_primary_action()
        self.run_button.configure(state="disabled")

    def _choose_audio(self) -> None:
        path = filedialog.askopenfilename(
            title="Elige una canción",
            filetypes=[
                ("Archivos de audio y video", "*.mp3 *.wav *.flac *.m4a *.ogg *.mp4 *.aac *.wma"),
                ("Todos los archivos", "*.*"),
            ],
        )
        if path:
            self.library_table.selection_remove(self.library_table.selection())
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

            if self.mixer is not None:
                self.mixer.close()
            self.mixer_placeholder.destroy()
            self.mixer = open_mixer(
                self.mixer_host, folder, embedded=True, on_close=self._mixer_closed
            )
            if self.mixer is None:
                self._mixer_closed()
        except ImportError as exc:
            messagebox.showerror(
                "Falta sounddevice",
                "Instálalo en el entorno (demucs) con:\n\n"
                "python -m pip install sounddevice\n\n"
                f"Detalle: {exc}",
            )

    def _mixer_closed(self) -> None:
        self.mixer = None
        if self.mixer_host.winfo_exists():
            self.mixer_placeholder = ttk.Label(
                self.mixer_host,
                text="El mezclador aparecerá aquí al abrir una canción de la biblioteca.",
                anchor="center",
                justify="center",
            )
            self.mixer_placeholder.pack(fill="both", expand=True)

    def _close_app(self) -> None:
        if self.mixer is not None:
            if self.mixer.exporting:
                messagebox.showinfo(
                    "Exportación en curso",
                    "Espera a que termine de guardarse la mezcla antes de cerrar.",
                    parent=self.root,
                )
                return
            self.mixer.close()
        self.root.destroy()

    def _open_library(self) -> None:
        """Compatibility helper: focus the library embedded in the main window."""
        self.library_table.focus_set()

    def _select_library_song(self, song: dict[str, str] | None) -> None:
        if song is None:
            self.selected_library_song = None
            self.status.set("Elige una canción de la biblioteca o añade una nueva.")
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
            if self.audio_path.get() and Path(self.audio_path.get()).is_file():
                self.run_button.configure(text="Separar canción", state="normal")
            else:
                self.run_button.configure(text="Separar canción", state="disabled")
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
        completed = self._find_library_song(source=self.current_audio)
        self._refresh_library(select_song=completed)


if __name__ == "__main__":
    app = tk.Tk()
    DemucsWindow(app)
    app.mainloop()
