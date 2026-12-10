"""Persistent local library of source songs and their Demucs WAV stems."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable


def _key(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve()).casefold()


class SongLibrary:
    def __init__(self) -> None:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        self.file = base / "DemucsDesktop" / "library.json"
        self.songs: list[dict[str, str]] = []
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            self.songs = data.get("songs", [])
        except (OSError, ValueError, TypeError):
            self.songs = []

    def save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.file.with_suffix(".tmp")
        temp.write_text(json.dumps({"songs": self.songs}, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.file)

    def add_song(self, source: str | Path, stems: str | Path | None = None) -> None:
        source_path = Path(source).expanduser().resolve()
        ident = _key(source_path)
        for song in self.songs:
            if song.get("source") and _key(song["source"]) == ident:
                if stems:
                    song["stems"] = str(Path(stems).expanduser().resolve())
                song["title"] = source_path.stem
                self.save()
                return
        self.songs.append({
            "title": source_path.stem,
            "source": str(source_path),
            "stems": str(Path(stems).expanduser().resolve()) if stems else "",
        })
        self.save()

    def add_stems(self, folder: str | Path) -> None:
        path = Path(folder).expanduser().resolve()
        if not any(path.glob("*.wav")):
            raise ValueError("La carpeta seleccionada no contiene pistas WAV.")
        title = path.name
        for song in self.songs:
            if song.get("title", "").casefold() == title.casefold():
                song["stems"] = str(path)
                self.save()
                return
        self.songs.append({"title": title, "source": "", "stems": str(path)})
        self.save()


class LibraryWindow:
    def __init__(
        self,
        parent: tk.Misc,
        library: SongLibrary,
        on_select: Callable[[dict[str, str] | None], None],
    ) -> None:
        self.library = library
        self.on_select = on_select
        self.window = tk.Toplevel(parent)
        self.window.title("Biblioteca de canciones")
        self.window.geometry("760x440")
        self.window.minsize(600, 320)

        outer = ttk.Frame(self.window, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Biblioteca", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text="Añade canciones o carpetas de stems; selecciona una y pulsa Aceptar para volver.",
        ).pack(anchor="w", pady=(2, 10))

        self.table = ttk.Treeview(outer, columns=("state", "source"), show="headings", selectmode="extended")
        self.table.heading("state", text="Estado")
        self.table.heading("source", text="Canción")
        self.table.column("state", width=125, stretch=False)
        self.table.column("source", width=480)
        self.table.pack(fill="both", expand=True)
        self.table.bind("<Double-1>", lambda _event: self.accept())
        self.table.bind("<Delete>", lambda _event: self.remove_selected())
        self.table.bind("<Control-a>", self._select_all)
        self.window.protocol("WM_DELETE_WINDOW", self.window.destroy)

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Añadir canción…", command=self.add_song).pack(side="left")
        ttk.Button(buttons, text="Añadir carpeta…", command=self.add_folder).pack(side="left", padx=6)
        ttk.Button(buttons, text="Quitar seleccionadas", command=self.remove_selected).pack(side="left")
        ttk.Button(buttons, text="Aceptar", command=self.accept).pack(side="right")
        self.refresh()

    def refresh(self) -> None:
        self.table.delete(*self.table.get_children())
        for index, song in enumerate(self.library.songs):
            folder = Path(song.get("stems", "")) if song.get("stems") else None
            has_wav = bool(folder and folder.is_dir() and any(folder.glob("*.wav")))
            has_mp3 = bool(folder and folder.is_dir() and any(folder.glob("*.mp3")))
            source = song.get("source", "")
            self.table.insert(
                "", "end", iid=str(index),
                values=("Lista (WAV)" if has_wav else "Solo MP3" if has_mp3 else "Por separar", source or "(sin original)"),
                text=song.get("title", ""),
            )
            self.table.set(str(index), "source", song.get("title", "Canción"))

    def add_song(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.window,
            title="Añade una canción a la biblioteca",
            filetypes=[("Audio", "*.mp3 *.wav *.flac *.m4a *.ogg *.aac *.wma *.mp4"), ("Todos", "*.*")],
        )
        if not path:
            return
        self.library.add_song(path)
        self.refresh()
        self._select_rows(lambda song: song.get("source", "").casefold() == str(Path(path).resolve()).casefold())

    def add_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self.window, title="Elige la carpeta con carpetas de stems WAV")
        if not folder:
            return
        root = Path(folder)
        wav_folders = sorted({path.parent for path in root.rglob("*.wav")})
        if not wav_folders:
            messagebox.showerror("No hay stems WAV", "No encontré pistas WAV en esa carpeta ni en sus subcarpetas.", parent=self.window)
            return
        for stem_folder in wav_folders:
            self.library.add_stems(stem_folder)
        self.refresh()
        self._select_rows(lambda song: song.get("stems", "") in {str(p.resolve()) for p in wav_folders})

    def remove_selected(self) -> None:
        selected = self.table.selection()
        if not selected:
            messagebox.showinfo("Elige canciones", "Selecciona una o varias filas para quitarlas de la biblioteca.", parent=self.window)
            return
        if not messagebox.askyesno(
            "Quitar de la biblioteca",
            f"¿Quitar {len(selected)} entrada(s) de la biblioteca?\n\n"
            "Esto solo elimina las entradas de la lista; los archivos MP3 y WAV permanecen en sus carpetas.",
            parent=self.window,
        ):
            return
        indices = sorted((int(item) for item in selected), reverse=True)
        for index in indices:
            del self.library.songs[index]
        self.library.save()
        self.refresh()

    def _select_all(self, _event=None):
        self.table.selection_set(self.table.get_children())
        return "break"

    def _select_rows(self, predicate: Callable[[dict[str, str]], bool]) -> None:
        rows = [str(index) for index, song in enumerate(self.library.songs) if predicate(song)]
        if rows:
            self.table.selection_set(rows)
            self.table.see(rows[0])

    def accept(self) -> None:
        selection = self.table.selection()
        if selection:
            self.on_select(self.library.songs[int(selection[0])])
        else:
            self.on_select(None)
        self.window.destroy()
