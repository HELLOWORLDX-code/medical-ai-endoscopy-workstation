"""PyInstaller entry point for the Tauri-controlled local API service."""

import multiprocessing

from backend_api.run import main


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
