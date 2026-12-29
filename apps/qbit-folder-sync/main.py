#!/usr/bin/env python

import os
import sys
import logging
import shutil
import time
from pathlib import Path
from typing import Dict, Any, Optional, List

# using python-qbittorrent library (make sure it's installed)
try:
    import requests  # comes with python-qbittorrent
    from qbittorrent import Client
except ImportError:
    print(
        "error: 'python-qbittorrent' library not found. pip install python-qbittorrent",
        file=sys.stderr,
    )
    sys.exit(1)

# --- configuration ---
# load config from environment variables w/ defaults
config = {
    "qbit_url": os.getenv("QBIT_URL", "http://localhost:8080"),
    "qbit_user": os.getenv("QBIT_USER"),
    "qbit_pass": os.getenv("QBIT_PASS"),
    "input_dir": Path(
        os.getenv("INPUT_DIR", "/data/downloads")
    ),  # where completed torrents are stored
    "output_dir": Path(
        os.getenv("OUTPUT_DIR", "/data/output")
    ),  # where to create links/copies
    "desired_trackers": set(
        filter(None, os.getenv("DESIRED_TRACKERS", "").split(","))
    ),  # comma-separated tracker urls (or parts)
    "skip_categories": set(
        filter(None, os.getenv("SKIP_CATEGORIES", "").split(","))
    ),  # comma-separated qbittorrent categories that something else takes care of
    "link_mode": os.getenv("LINK_MODE", "hardlink").lower(),  # 'hardlink' or 'copy'
    "log_level": os.getenv("LOG_LEVEL", "INFO").upper(),
    "connection_retries": int(os.getenv("CONNECTION_RETRIES", "3")),
    "connection_retry_delay": int(os.getenv("CONNECTION_RETRY_DELAY", "5")),
}

# --- logging setup ---
logging.basicConfig(
    level=config["log_level"],
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("qbit-sync")
# tone down noisy libraries
logging.getLogger("requests").setLevel(logging.WARN)
logging.getLogger("urllib3").setLevel(logging.WARN)


# a request to qbittorrent that fails with one of these is tried again: the connection was
# reset or timed out, which says nothing about the torrent. an http error status is not in here.
TRANSIENT_ERRORS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
    ConnectionError,
    TimeoutError,
)
REQUEST_TRIES = 3
REQUEST_RETRY_PAUSE = 1  # seconds before the second try; grows with each further try


# --- helper functions ---
def sanitize_filename(name: str) -> str:
    """basic sanitization for creating directory names."""
    name = name.replace(" ", ".")
    return "".join(c for c in name if c.isalnum() or c in (".", "-", "_"))


def connect_client(
    retries: int = config["connection_retries"],
    delay: int = config["connection_retry_delay"],
) -> Optional[Client]:
    """establish connection to qbittorrent with retries."""
    for attempt in range(retries + 1):
        try:
            logger.info(f"connecting to qbittorrent at {config['qbit_url']}...")
            client = Client(config["qbit_url"])

            # only try to login if credentials are provided
            if config["qbit_user"] and config["qbit_pass"]:
                client.login(username=config["qbit_user"], password=config["qbit_pass"])
                logger.info("authenticated successfully")
            else:
                logger.info("no credentials provided, skipping authentication")

            logger.info(
                "connection successful. client version: %s, api version: %s",
                client.qbittorrent_version,
                client.api_version,
            )
            return client
        except Exception as e:
            logger.warning(
                f"connection attempt {attempt + 1}/{retries + 1} failed: {e}"
            )
            if attempt < retries:
                logger.info(f"retrying in {delay} seconds...")
                time.sleep(delay)
            else:
                logger.error("failed to connect to qbittorrent after multiple retries.")
                return None
    return None


class QbitSync:
    """handles the torrent syncing logic."""

    def __init__(self, client: Client, cfg: Dict[str, Any]):
        self.client = client
        self.cfg = cfg
        self.input_dir = cfg["input_dir"]
        self.output_dir = cfg["output_dir"]
        self.desired_trackers = cfg["desired_trackers"]
        self.skip_categories = cfg["skip_categories"]
        self.link_mode = cfg["link_mode"]
        # everything that went wrong during the run; main() exits 1 when above 0
        self.failures = 0

        if not self.desired_trackers:
            logger.warning(
                "no desired_trackers specified. script will try to sync *all* completed torrents."
            )
        if self.link_mode not in ["hardlink", "copy"]:
            logger.error(
                f"invalid link_mode '{self.link_mode}'. must be 'hardlink' or 'copy'. exiting."
            )
            sys.exit(1)
        logger.info("sync configuration:")
        logger.info(f"  - qbit url: {self.cfg['qbit_url']}")
        logger.info(f"  - input dir: {self.input_dir}")
        logger.info(f"  - output dir: {self.output_dir}")
        logger.info(f"  - desired trackers: {self.desired_trackers or 'any'}")
        logger.info(f"  - skipped categories: {self.skip_categories or 'none'}")
        logger.info(f"  - link mode: {self.link_mode}")

    def _request(self, what: str, func, *args, **kwargs):
        """call the client; on a connection error try again, up to REQUEST_TRIES tries.

        the last connection error and any other error are raised to the caller."""
        for attempt in range(1, REQUEST_TRIES + 1):
            try:
                return func(*args, **kwargs)
            except TRANSIENT_ERRORS as e:
                if attempt == REQUEST_TRIES:
                    raise
                pause = REQUEST_RETRY_PAUSE * attempt
                logger.warning(
                    f"connection error {what} (try {attempt}/{REQUEST_TRIES}), retrying in {pause}s: {e}"
                )
                time.sleep(pause)

    def _is_desired_torrent(self, torrent_info: Dict[str, Any]) -> bool:
        """check if the torrent matches the desired trackers."""
        if not self.desired_trackers:
            return True  # sync all if no specific trackers are desired

        try:
            trackers = self._request(
                "getting trackers",
                self.client.get_torrent_trackers,
                torrent_info["hash"],
            )
            for tracker in trackers:
                if any(dt in tracker["url"] for dt in self.desired_trackers):
                    logger.debug(
                        f"torrent '{torrent_info['name']}' matched desired tracker via url '{tracker['url']}'"
                    )
                    return True
            logger.debug(
                f"torrent '{torrent_info['name']}' did not match any desired trackers."
            )
            return False
        except Exception as e:
            logger.exception(
                f"unexpected error getting trackers for '{torrent_info['name']}': {e}"
            )
            self.failures += 1
            return False

    def _get_torrent_properties(self, torrent_hash: str) -> Optional[Dict[str, Any]]:
        """fetch torrent properties."""
        try:
            return self._request(
                "getting properties", self.client.get_torrent, torrent_hash
            )
        except Exception as e:
            logger.exception(
                f"unexpected error getting properties for hash {torrent_hash}: {e}"
            )
            return None

    def _get_torrent_files(self, torrent_hash: str) -> Optional[List[Dict[str, Any]]]:
        """fetch list of files for a torrent."""
        try:
            return self._request(
                "getting files", self.client.get_torrent_files, torrent_hash
            )
        except Exception as e:
            logger.exception(
                f"unexpected error getting files for hash {torrent_hash}: {e}"
            )
            return None

    def _link_or_copy_file(self, src: Path, dst: Path) -> bool:
        """create link or copy file based on configuration."""
        if dst.exists():
            logger.debug(f"destination exists, skipping: {dst}")
            return True

        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if self.link_mode == "hardlink":
                logger.debug(f"hardlinking: {src} -> {dst}")
                os.link(src, dst)
            elif self.link_mode == "copy":
                logger.debug(f"copying: {src} -> {dst}")
                shutil.copy2(src, dst)
            else:
                logger.error(f"internal error: invalid link_mode '{self.link_mode}'")
                return False
            return True
        except FileNotFoundError:
            logger.error(f"source file not found: {src}")
            return False
        except OSError as e:
            logger.error(f"os error linking/copying {src} to {dst}: {e}")
            if (
                self.link_mode == "hardlink"
                and "invalid cross-device link" in str(e).lower()
            ):
                logger.warning(
                    "hardlink failed (likely cross-device). consider setting link_mode=copy if source/dest are on different filesystems."
                )
            return False
        except Exception as e:
            logger.exception(f"unexpected error linking/copying {src} to {dst}: {e}")
            return False

    def process_torrent(self, torrent_info: Dict[str, Any]) -> None:
        """process a single torrent: get files, calculate paths, link/copy."""
        torrent_hash = torrent_info.get("hash")
        torrent_name = torrent_info.get("name", f"unknown_hash_{torrent_hash}")
        if not torrent_hash:
            logger.error(f"torrent info missing 'hash': {torrent_info}")
            self.failures += 1
            return

        logger.info(f"processing torrent: {torrent_name}")

        properties = self._get_torrent_properties(torrent_hash)
        if not properties:
            logger.warning(
                f"skipping torrent '{torrent_name}' due to error fetching properties."
            )
            self.failures += 1
            return

        files = self._get_torrent_files(torrent_hash)
        if not files:
            logger.warning(
                f"skipping torrent '{torrent_name}' due to error fetching file list."
            )
            self.failures += 1
            return

        sanitized_name = sanitize_filename(torrent_name)
        torrent_out_dir = self.output_dir / sanitized_name

        success_count = 0
        fail_count = 0
        for f in files:
            file_name = f.get("name")
            if not file_name:
                logger.warning(
                    f"torrent '{torrent_name}' has file info missing 'name': {f}"
                )
                fail_count += 1
                continue

            # Build source and destination paths
            src_path = self.input_dir / file_name
            dst_path = torrent_out_dir / file_name

            if self._link_or_copy_file(src_path, dst_path):
                success_count += 1
            else:
                fail_count += 1

        if fail_count > 0:
            self.failures += fail_count
            logger.warning(
                f"finished processing '{torrent_name}' with {success_count} successful links/copies and {fail_count} failures."
            )
        else:
            logger.info(
                f"successfully processed '{torrent_name}' ({success_count} files)."
            )

    def sync_torrents(self) -> int:
        """main sync logic: find completed torrents and process them.

        returns the number of failures (0 = everything synced)."""
        logger.info("starting sync run...")
        try:
            all_completed = self._request(
                "retrieving torrent list",
                self.client.torrents,
                filter="completed",
                get_torrent_generic_properties=False,
            )
            logger.info(f"found {len(all_completed)} completed torrents.")
        except Exception as e:
            logger.exception(f"unexpected error retrieving torrent list: {e}")
            self.failures += 1
            return self.failures

        processed_count = 0
        for torrent in all_completed:
            if torrent.get("category") in self.skip_categories:
                continue
            if self._is_desired_torrent(torrent):
                self.process_torrent(torrent)
                processed_count += 1
            else:
                logger.debug(
                    f"skipping torrent '{torrent.get('name', 'unknown')}' as it doesn't match desired trackers."
                )

        logger.info(
            f"sync run finished. processed {processed_count} matching torrents, {self.failures} failures."
        )
        return self.failures


def main():
    logger.info("qbit-sync starting up for a single run...")

    exit_code = 0
    qbit_client = connect_client()

    if not qbit_client:
        logger.critical("failed to establish connection to qbittorrent. exiting.")
        exit_code = 1
    else:
        try:
            syncer = QbitSync(qbit_client, config)
            failures = syncer.sync_torrents()
            if failures:
                logger.error(f"qbit-sync run had {failures} failures.")
                exit_code = 1
            else:
                logger.info("qbit-sync run complete.")
        except Exception as e:
            logger.exception(
                f"an unexpected error occurred during the sync process: {e}"
            )
            exit_code = 1
        # no finally needed here as we exit below

    logger.info("qbit-sync finished.")
    sys.exit(exit_code)


# --- main execution ---
if __name__ == "__main__":
    main()
