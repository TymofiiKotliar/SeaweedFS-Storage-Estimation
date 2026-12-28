# 1. Make the requests from down and up and collect the GUIDs in a list:
# https://obcan.justice.sk/pilot/api/ress-isu-service/v1/rozhodnutie?vydaniaDo=26.12.2026&sortDirection=DESC&size=1000
# https://obcan.justice.sk/pilot/api/ress-isu-service/v1/rozhodnutie?vydaniaDo=26.12.2026&sortDirection=ASC&size=1000

# 2. Go through the list of GUIDs 1-by-1 and download the files from fields 'url' to dir sample/.
# If no url is actually present or file couldn't be downloaded - increment the counter and print it in the end of the run.
# https://obcan.justice.sk/pilot/api/ress-isu-service/v1/rozhodnutie/<GUID>

import requests as r
import json
import hashlib
from datetime import date

class SORT_MODE:
    DESC = "DESC"
    ASC = "ASC"

def generate_metadata_links(number_of_records=4741367,
                            records_per_page=50, 
                            max_links=1000,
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

LOOP_PRINT_STAMP = lambda i, guid: f" record id: {i}, GUID: {guid} \n"

# For reproducabiility enter the date by hand
metadata_links = generate_metadata_links(date="01.01.2027")
guid_link = "https://obcan.justice.sk/pilot/api/ress-isu-service/v1/rozhodnutie/<GUID>"

session = r.Session()

# 1. Collect the GUIDs
raw_responses = []

## 1.1 Fetch raw responses
for i, link in enumerate(metadata_links):
    try:
        response = session.get(url=link, timeout=10)
        response.raise_for_status()

        raw_responses.append(response.text)
        print(f"SUCCESFULLY FETCHED in iteration {i}/{len(metadata_links)} link {link}")
    except r.RequestException:
        print(f"ERROR: Request failed - iteration {i}, link: {link}")
        continue
## 1.2 Extract GUIDs from raw responses
guids = []

for i, raw_json in enumerate(raw_responses):
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as err:
        print(f"Invalid JSON at line {err.lineno}, col {err.colno}, iteartion {i}")
        continue

    if not isinstance(data, dict):
        print("Data is not a dict")
        continue
    
    decisions = data.get("rozhodnutieList") or []
    guids.extend(
        item["guid"]
        for item in decisions
        if isinstance(item, dict) and item.get("guid")
    )

print(f"SUCCESSFULLY EXTRACTED {len(guids)} GUIDs / {len(metadata_links)} links")

# 2. Pull records by GUID and download PDFs
failed_fetch_counter = 0
# 2.1 Fetch record by GUID
for i, guid in enumerate(guids):
    try:
        response = session.get(guid_link.replace("<GUID>", guid), timeout=10)
    except r.RequestException:
        failed_fetch_counter += 1
        print("Request failed," + LOOP_PRINT_STAMP(i, guid))
        continue
    
    if not response.ok:
        print(f"Couldn't fetch" + LOOP_PRINT_STAMP(i, guid))
        failed_fetch_counter += 1
        continue

    # 2.2 Extract PDF URL and download it
    try:
        data = json.loads(response.text)
    except json.JSONDecodeError as err:
        failed_fetch_counter += 1
        print(f"Invalid JSON at line {err.lineno}, col {err.colno}" + LOOP_PRINT_STAMP(i, guid))
        continue

    if not isinstance(data, dict):
        failed_fetch_counter += 1
        print(f"Data is not a dict," + LOOP_PRINT_STAMP(i, guid))
        continue

    url = (data.get("dokument") or {}).get("url")
    if not url:
        failed_fetch_counter += 1
        print(f"URL field is absent," + LOOP_PRINT_STAMP(i, guid))
        continue
    
    pdf_name = hashlib.sha256(url.encode("utf-8")).hexdigest() + ".pdf"
    dest = "samples/" + pdf_name

    try: 
        with session.get(url, stream=True, timeout=15) as r_stream:
            r_stream.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r_stream.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
        print("SUCCESSFULLY DONWLOADED" + LOOP_PRINT_STAMP(i, guid))
    except r.RequestException:
        failed_fetch_counter += 1
        print("Failed to download PDF," + LOOP_PRINT_STAMP(i, guid))
        

print(f"Failed fetch counter = {failed_fetch_counter}\n")

