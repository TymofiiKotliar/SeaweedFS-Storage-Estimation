'''
1. Collect the metadata links - they provide the GUIDs of single cases that will be later used to extract PDFs.
Sampling is done via URL parameter "page=" either linarly of using fibonacci sequence.

2. Go through the list of GUIDs 1-by-1 and download the files from fields 'url' to dir slovak_samples/.
If no url is actually present or file couldn't be downloaded - increment the counter and print it in the end of the run.

3. Write the stats of the run to logs/slovak_run_<timestamp>.txt.

Usage from main:
    from slovak_pipeline import run, SlovakConfig
    exit_code = run()                           # default settings
    exit_code = run(SlovakConfig(max_links=5))  # custom settings
'''

import requests as r
import json
import hashlib
from datetime import date, datetime
from pathlib import Path
import logging
import shutil
from dataclasses import dataclass
from enum import IntEnum

class SORT_MODE:
    DESC = "DESC"
    ASC = "ASC"

class ExitCode(IntEnum):
    SUCCESS = 0       # everything was fetched and downloaded
    PARTIAL = 1       # finished, but some links or records failed
    NO_GUIDS = 2      # no GUIDs collected, nothing to download
    NO_DOWNLOADS = 3  # GUIDs collected, but no PDF downloaded
    ERROR = 4         # unexpected error (or invalid config), see the log

@dataclass(frozen=True)
class SlovakConfig:
    number_of_records: int = 4741367
    records_per_page: int = 50
    max_links: int = 40
    fibonacci: bool = True
    page_step: int = 1
    sort: str = SORT_MODE.DESC
    records_until_date: str = "01.01.2027"
    out_dir: Path = Path("slovak_samples")
    logs_dir: Path = Path("logs")

@dataclass
class RunStats:
    links_total: int = 0
    failed_listing_counter: int = 0
    guids_found: int = 0
    pdfs_downloaded: int = 0
    failed_fetch_counter: int = 0

def generate_metadata_links(number_of_records=4741367,
                            records_per_page=50,
                            max_links=40,
                            fibonacci = True,
                            page_step = 1,
                            sort=SORT_MODE.DESC,
                            date=date.today().strftime("%d.%m.%Y")):
    if number_of_records <= 0 or records_per_page <= 0 or page_step <= 0:
        raise ValueError(f"ERROR in generate_metadata_links: invalid int parameters.")
    if records_per_page > number_of_records:
        raise ValueError(f"ERROR in generate_metadata_links: records_per_page ({records_per_page}) > number_of_records ({number_of_records})")

    GENERIC_LINK = f"https://obcan.justice.sk/pilot/api/ress-isu-service/v1/rozhodnutie?vydaniaDo={date}&sortDirection={sort}&page=<PAGE>&size={records_per_page}"

    links = []
    last_full_page_number = int(number_of_records/records_per_page)

    if fibonacci:
        def fib_count(last: int):
            a, b = 1, 2
            while a <= last:
                yield a
                a, b = b, a + b

        pages_seq = fib_count(last_full_page_number)
    else:
        pages_seq = range(1, last_full_page_number + 2, page_step)

    for i in pages_seq:
        if len(links) >= max_links:
            break

        links.append(GENERIC_LINK.replace("<PAGE>", str(i)))

    return links

logger = logging.getLogger(__name__)

LOOP_PRINT_STAMP = lambda i, total, guid: f" record {i}/{total}, GUID: {guid}"

guid_link = "https://obcan.justice.sk/pilot/api/ress-isu-service/v1/rozhodnutie/<GUID>"

# 1. Collect the GUIDs
def collect_guids(session, metadata_links, stats):
    raw_responses = []

    ## 1.1 Fetch raw responses
    for i, link in enumerate(metadata_links):
        try:
            response = session.get(url=link, timeout=10)
            response.raise_for_status()

            raw_responses.append(response.text)
            logger.info(f"SUCCESFULLY FETCHED in iteration {i + 1}/{len(metadata_links)} link {link}")
        except r.RequestException:
            stats.failed_listing_counter += 1
            logger.error(f"Request failed - iteration {i + 1}/{len(metadata_links)}, link: {link}")
            continue

    ## 1.2 Extract GUIDs from raw responses
    guids = []

    for i, raw_json in enumerate(raw_responses):
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError as err:
            stats.failed_listing_counter += 1
            logger.error(f"Invalid JSON at line {err.lineno}, col {err.colno}, iteartion {i}")
            continue

        if not isinstance(data, dict):
            stats.failed_listing_counter += 1
            logger.error("Data is not a dict")
            continue

        decisions = data.get("rozhodnutieList") or []
        guids.extend(
            item["guid"]
            for item in decisions
            if isinstance(item, dict) and item.get("guid")
        )

    logger.info(f"SUCCESSFULLY EXTRACTED {len(guids)} GUIDs / {len(metadata_links)} links")
    return guids

# 2. Pull records by GUID and download PDFs
def download_pdfs(session, guids, out_dir, stats):
    # Clean the directory once, before the loop
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 2.1 Fetch record by GUID
    for i, guid in enumerate(guids):
        stamp = LOOP_PRINT_STAMP(i + 1, len(guids), guid)
        try:
            response = session.get(guid_link.replace("<GUID>", guid), timeout=10)
        except r.RequestException:
            stats.failed_fetch_counter += 1
            logger.error("Request failed," + stamp)
            continue

        if not response.ok:
            stats.failed_fetch_counter += 1
            logger.error(f"Couldn't fetch (HTTP {response.status_code})," + stamp)
            continue

        # 2.2 Extract PDF URL and download it
        try:
            data = json.loads(response.text)
        except json.JSONDecodeError as err:
            stats.failed_fetch_counter += 1
            logger.error(f"Invalid JSON at line {err.lineno}, col {err.colno}," + stamp)
            continue

        if not isinstance(data, dict):
            stats.failed_fetch_counter += 1
            logger.error(f"Data is not a dict," + stamp)
            continue

        document = data.get("dokument")
        url = document.get("url") if isinstance(document, dict) else None
        if not url:
            stats.failed_fetch_counter += 1
            logger.error(f"URL field is absent," + stamp)
            continue

        pdf_name = hashlib.sha256(url.encode("utf-8")).hexdigest() + ".pdf"
        dest = out_dir / pdf_name

        try:
            with session.get(url, stream=True, timeout=15) as r_stream:
                r_stream.raise_for_status()
                with open(dest, "wb") as f:
                    for chunk in r_stream.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
            stats.pdfs_downloaded += 1
            logger.info("SUCCESSFULLY DONWLOADED" + stamp)
        except (r.RequestException, OSError):
            dest.unlink(missing_ok=True)  # do not keep a half-written PDF
            stats.failed_fetch_counter += 1
            logger.error("Failed to download PDF," + stamp)

    logger.info(f"Failed fetch counter = {stats.failed_fetch_counter}")

# 3. Stats of the run
def choose_exit_code(stats):
    if stats.guids_found == 0:
        return ExitCode.NO_GUIDS
    if stats.pdfs_downloaded == 0:
        return ExitCode.NO_DOWNLOADS
    if stats.failed_listing_counter > 0 or stats.failed_fetch_counter > 0:
        return ExitCode.PARTIAL
    return ExitCode.SUCCESS

def write_stats(config, stats, started, exit_code):
    finished = datetime.now()
    text = (
        f"Slovak pipeline run\n"
        f"Started:   {started:%Y-%m-%d %H:%M:%S}\n"
        f"Finished:  {finished:%Y-%m-%d %H:%M:%S}\n"
        f"Duration:  {finished - started}\n"
        f"Exit code: {exit_code.value} ({exit_code.name})\n"
        f"\n"
        f"Config: {config}\n"
        f"\n"
        f"1. Listing links:  {stats.links_total}\n"
        f"   Failed links:   {stats.failed_listing_counter}\n"
        f"   GUIDs found:    {stats.guids_found}\n"
        f"2. PDFs downloaded: {stats.pdfs_downloaded} / {stats.guids_found}\n"
        f"   Failed records:  {stats.failed_fetch_counter}\n"
        f"\n"
        f"Total failures: {stats.failed_listing_counter + stats.failed_fetch_counter}\n"
    )

    config.logs_dir.mkdir(parents=True, exist_ok=True)
    path = config.logs_dir / f"slovak_run_{started:%Y%m%d_%H%M%S}.txt"
    path.write_text(text, encoding="utf-8")
    logger.info(f"Stats written to {path}")

# Entry point
def run(config=None):
    config = config or SlovakConfig()

    # Show progress in the console, unless the caller set up logging already
    if not logger.hasHandlers():
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    started = datetime.now()
    stats = RunStats()
    try:
        metadata_links = generate_metadata_links(number_of_records=config.number_of_records,
                                                 records_per_page=config.records_per_page,
                                                 max_links=config.max_links,
                                                 fibonacci=config.fibonacci,
                                                 page_step=config.page_step,
                                                 sort=config.sort,
                                                 date=config.records_until_date)
        stats.links_total = len(metadata_links)

        session = r.Session()
        guids = collect_guids(session, metadata_links, stats)
        stats.guids_found = len(guids)
        if guids:
            download_pdfs(session, guids, config.out_dir, stats)

        exit_code = choose_exit_code(stats)
    except Exception:
        logger.exception("Pipeline stopped by an unexpected error")
        exit_code = ExitCode.ERROR

    try:
        write_stats(config, stats, started, exit_code)
    except OSError:
        logger.exception("Couldn't write the stats file")

    logger.info(f"Slovak pipeline finished with exit code {exit_code.value} ({exit_code.name})")
    return exit_code.value

if __name__ == "__main__":
    raise SystemExit(run())
