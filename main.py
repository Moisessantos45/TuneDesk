import json
import threading
from pathlib import Path
from queue import Queue
from tkinter import Tk, StringVar, ttk, filedialog, messagebox, Canvas

import deezer
from deezspot.deezloader import DeeLogin

CONFIG_PATH = Path("config.json")
DEFAULT_DOWNLOAD_DIR = Path("downloads")
SEARCH_TYPES = [
    ("Track", "track"),
    ("Album", "album"),
    ("Artist", "artist"),
    ("Playlist", "playlist"),
]
SAFE_METHOD_SAVE = 1
QUALITY_OPTIONS = [
    ("MP3 320", "MP3_320"),
    ("MP3 128", "MP3_128"),
    ("FLAC", "FLAC"),
]


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(data: dict) -> None:
    try:
        with CONFIG_PATH.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
    except OSError:
        pass


def ensure_download_dir(path: str) -> str:
    target = Path(path).expanduser() if path else DEFAULT_DOWNLOAD_DIR
    target.mkdir(parents=True, exist_ok=True)
    return str(target)


class DeezerApp:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title("Deezer Downloader")
        self.client = deezer.Client()
        self.queue: Queue = Queue()
        self.login = None

        config = load_config()
        self.arl_var = StringVar(value=config.get("arl", ""))
        self.query_var = StringVar(value=config.get("last_query", ""))
        self.search_type_var = StringVar(value=config.get("search_type", "track"))
        quality_value = config.get("quality", "MP3_320")
        value_to_label = {value: label for label, value in QUALITY_OPTIONS}
        quality_label = value_to_label.get(quality_value, quality_value)
        self.quality_var = StringVar(value=quality_label)
        self.download_dir_var = StringVar(
            value=config.get("download_dir", str(DEFAULT_DOWNLOAD_DIR))
        )
        self.status_var = StringVar(value="Ready")

        self._build_ui()
        self._poll_queue()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=12)
        main.grid(row=0, column=0, sticky="nsew")

        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)

        form = ttk.Frame(main)
        form.grid(row=0, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Search").grid(row=0, column=0, sticky="w", pady=2)
        ttk.Entry(form, textvariable=self.query_var).grid(
            row=0, column=1, sticky="ew", pady=2
        )

        type_frame = ttk.Frame(form)
        type_frame.grid(row=1, column=1, sticky="w", pady=2)
        ttk.Label(form, text="Type").grid(row=1, column=0, sticky="w", pady=2)
        for label, value in SEARCH_TYPES:
            ttk.Radiobutton(
                type_frame,
                text=label,
                value=value,
                variable=self.search_type_var,
            ).pack(side="left", padx=(0, 8))

        ttk.Label(form, text="ARL").grid(row=2, column=0, sticky="w", pady=2)
        ttk.Entry(form, textvariable=self.arl_var, show="*").grid(
            row=2, column=1, sticky="ew", pady=2
        )

        ttk.Label(form, text="Quality").grid(row=3, column=0, sticky="w", pady=2)
        quality_menu = ttk.Combobox(
            form,
            textvariable=self.quality_var,
            values=[label for label, _value in QUALITY_OPTIONS],
            state="readonly",
            width=12,
        )
        quality_menu.grid(row=3, column=1, sticky="w", pady=2)

        ttk.Label(form, text="Download to").grid(
            row=4, column=0, sticky="w", pady=2
        )
        download_row = ttk.Frame(form)
        download_row.grid(row=4, column=1, sticky="ew", pady=2)
        download_row.columnconfigure(0, weight=1)
        ttk.Entry(download_row, textvariable=self.download_dir_var).grid(
            row=0, column=0, sticky="ew"
        )
        ttk.Button(download_row, text="Browse", command=self.pick_folder).grid(
            row=0, column=1, padx=(6, 0)
        )

        ttk.Button(main, text="Search", command=self.on_search).grid(
            row=1, column=0, sticky="ew", pady=(8, 6)
        )

        self.results_frame = ttk.Frame(main)
        self.results_frame.grid(row=2, column=0, sticky="nsew")
        self.results_frame.columnconfigure(0, weight=1)
        self.results_frame.rowconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)

        self.canvas = Canvas(self.results_frame, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")

        scrollbar = ttk.Scrollbar(self.results_frame, orient="vertical", command=self.canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.results_container = ttk.Frame(self.canvas)
        self.results_container.columnconfigure(0, weight=1)
        self.canvas_window = self.canvas.create_window(
            (0, 0), window=self.results_container, anchor="nw"
        )
        self.results_container.bind("<Configure>", self._sync_scroll_region)
        self.canvas.bind("<Configure>", self._resize_results_width)

        self._render_results_header()

        ttk.Label(main, textvariable=self.status_var).grid(
            row=3, column=0, sticky="ew", pady=(6, 0)
        )

    def pick_folder(self) -> None:
        path = filedialog.askdirectory(title="Select download folder")
        if path:
            self.download_dir_var.set(path)

    def on_search(self) -> None:
        query = self.query_var.get().strip()
        if not query:
            messagebox.showinfo("Search", "Enter a search query.")
            return

        self.status_var.set("Searching...")
        self.clear_results()
        threading.Thread(target=self._search_worker, daemon=True).start()

    def _search_worker(self) -> None:
        query = self.query_var.get().strip()
        search_type = self.search_type_var.get()
        try:
            if search_type == "track":
                items = list(self.client.search(query))
            elif search_type == "album":
                items = list(self.client.search_albums(query))
            elif search_type == "artist":
                items = list(self.client.search_artists(query))
            else:
                items = list(self.client.search_playlists(query))
        except Exception as exc:
            self.queue.put(("error", f"Search failed: {exc}"))
            return

        results = []
        for item in items:
            if search_type == "track":
                label = f"{item.title} - {item.artist.name}"
            elif search_type == "album":
                label = f"{item.title} - {item.artist.name}"
            elif search_type == "artist":
                label = item.name
            else:
                label = item.title
            results.append({"id": item.id, "label": label, "type": search_type})

        self.queue.put(("results", results))

    def clear_results(self) -> None:
        for child in self.results_container.winfo_children():
            child.destroy()
        self._render_results_header()

    def add_result_row(self, row: int, result: dict) -> None:
        row_index = row + 1
        label = ttk.Label(
            self.results_container,
            text=f"{result['label']} - ID: {result['id']}",
        )
        label.grid(row=row_index, column=0, sticky="ew", pady=2)

        button = ttk.Button(
            self.results_container,
            text="Descargar",
            command=lambda: self.on_download(result),
        )
        button.grid(row=row_index, column=1, sticky="e", padx=(8, 0))

    def _render_results_header(self) -> None:
        ttk.Label(
            self.results_container,
            text="Resultados",
            font=("TkDefaultFont", 10, "bold"),
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))
        ttk.Label(
            self.results_container,
            text="Accion",
            font=("TkDefaultFont", 10, "bold"),
        ).grid(row=0, column=1, sticky="e", pady=(0, 6))

    def _sync_scroll_region(self, _event=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _resize_results_width(self, event) -> None:
        self.canvas.itemconfigure(self.canvas_window, width=event.width)

    def on_download(self, result: dict) -> None:
        if result["type"] != "track":
            messagebox.showinfo("Download", "Download is supported for tracks only.")
            return

        arl = self.arl_var.get().strip()
        if not arl:
            messagebox.showinfo("Download", "Enter your ARL token first.")
            return

        download_dir = ensure_download_dir(self.download_dir_var.get().strip())
        self.download_dir_var.set(download_dir)
        self.status_var.set("Downloading...")

        threading.Thread(
            target=self._download_worker,
            args=(arl, result["id"], download_dir, self.quality_var.get()),
            daemon=True,
        ).start()

    def _download_worker(
        self, arl: str, track_id: int, download_dir: str, quality_label: str
    ) -> None:
        try:
            if self.login is None or getattr(self.login, "arl", None) != arl:
                self.login = DeeLogin(arl=arl)
            link = f"https://www.deezer.com/track/{track_id}"
            requested_quality = self._quality_label_to_value(quality_label)
            tried = []
            for quality in self._quality_fallbacks(requested_quality):
                tried.append(quality)
                try:
                    self.login.download_trackdee(
                        link_track=link,
                        output_dir=download_dir,
                        quality_download=quality,
                        method_save=SAFE_METHOD_SAVE,
                    )
                    break
                except Exception as exc:
                    if not self._should_retry_quality(exc, quality, tried):
                        raise
            else:
                raise RuntimeError("Download failed for all available qualities.")
        except Exception as exc:
            self.queue.put(("error", f"Download failed: {exc}"))
            return
        self.queue.put(("status", "Download complete."))

    @staticmethod
    def _quality_fallbacks(requested_quality: str) -> list[str]:
        fallback_order = [requested_quality]
        if requested_quality != "MP3_128":
            fallback_order.append("MP3_128")
        return fallback_order

    @staticmethod
    def _quality_label_to_value(label: str) -> str:
        quality_map = {label: value for label, value in QUALITY_OPTIONS}
        return quality_map.get(label, label)

    @staticmethod
    def _should_retry_quality(exc: Exception, quality: str, tried: list[str]) -> bool:
        message = str(exc).lower()
        if "not available in this format" not in message:
            return False
        return quality != "MP3_128" and "MP3_128" not in tried

    def _poll_queue(self) -> None:
        while not self.queue.empty():
            event, payload = self.queue.get()
            if event == "results":
                self.clear_results()
                for idx, result in enumerate(payload):
                    self.add_result_row(idx, result)
                self.status_var.set(f"Results: {len(payload)}")
            elif event == "error":
                self.status_var.set(payload)
                messagebox.showerror("Error", payload)
            elif event == "status":
                self.status_var.set(payload)

        self.root.after(200, self._poll_queue)

    def on_close(self) -> None:
        save_config(
            {
                "arl": self.arl_var.get().strip(),
                "download_dir": self.download_dir_var.get().strip(),
                "last_query": self.query_var.get().strip(),
                "search_type": self.search_type_var.get(),
                "quality": self._quality_label_to_value(self.quality_var.get()),
            }
        )
        self.root.destroy()


def main() -> None:
    root = Tk()
    app = DeezerApp(root)
    root.minsize(720, 480)
    root.mainloop()


if __name__ == "__main__":
    main()
