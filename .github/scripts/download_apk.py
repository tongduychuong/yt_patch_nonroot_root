import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zipfile


# ============================================================
# CONFIG
# ============================================================

version = os.environ.get("VERSION")

if not version and len(sys.argv) > 1:
    version = sys.argv[1].strip()

if not version:
    print("ERROR: VERSION is missing")
    sys.exit(1)

# Nhận tên file đầu ra từ tham số dòng lệnh thứ 2 (nếu có), mặc định là "youtube.apk"
output_filename = "youtube.apk"
if len(sys.argv) > 2:
    output_filename = sys.argv[2].strip()

BASE = "https://www.apkmirror.com"
V = version.replace(".", "-")
UA = "Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/537.36 Chrome/140.0.0.0 Mobile Safari/537.36"
ARIA2_CONNECTIONS = os.environ.get("ARIA2_CONNECTIONS", "8").strip() or "8"
ALLOW_BUNDLE = os.environ.get("ALLOW_BUNDLE", "0").strip().lower() in ("1", "true", "yes")
MAX_HTML_RETRIES = 3


# ============================================================
# HELPERS
# ============================================================

def sleep(sec):
    time.sleep(sec)


def fetch_html(url):
    """
    Download HTML page using curl -> wget -> urllib.
    """
    if shutil.which("curl"):
        try:
            result = subprocess.run(
                [
                    "curl",
                    "-fsSL",
                    "--max-redirs", "10",
                    "--connect-timeout", "20",
                    "--max-time", "45",
                    "--retry", "2",
                    "-A", UA,
                    url,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore",
            )
            if result.returncode == 0 and result.stdout:
                return result.stdout
        except Exception as e:
            print(f"curl error: {e}")

    if shutil.which("wget"):
        try:
            result = subprocess.run(
                [
                    "wget",
                    "-q",
                    "--max-redirect=10",
                    "--timeout=45",
                    "--tries=2",
                    "-U", UA,
                    url,
                    "-O", "-",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore",
            )
            if result.stdout:
                return result.stdout
        except Exception as e:
            print(f"wget error: {e}")

    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=45) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"urllib error: {e}")
        return ""


def peek_remote_filename(url):
    if not shutil.which("curl"):
        return ""
    try:
        res = subprocess.run(
            [
                "curl",
                "-sIL",
                "--max-redirs", "10",
                "--connect-timeout", "10",
                "--max-time", "20",
                "-A", UA,
                url,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        headers = res.stdout or ""
        matches = re.findall(
            r'content-disposition:.*filename\*?=[\'"]?(?:UTF-8\'\')?([^;\r\n"\']+)',
            headers,
            re.I,
        )
        if matches:
            return urllib.parse.unquote(matches[-1].strip())
        loc_matches = re.findall(r'^location:\s*(\S+)', headers, re.I | re.M)
        if loc_matches:
            return os.path.basename(urllib.parse.urlparse(loc_matches[-1]).path)
    except Exception:
        pass
    return ""


def download_with_aria2c(url, filename):
    abs_path = os.path.abspath(filename)
    out_dir = os.path.dirname(abs_path) or "."
    out_name = os.path.basename(abs_path)
    os.makedirs(out_dir, exist_ok=True)

    subprocess.run(
        [
            "aria2c",
            "--console-log-level=warn",
            "--summary-interval=0",
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
            "--file-allocation=none",
            "--check-certificate=true",
            "--max-tries=5",
            "--retry-wait=2",
            "--connect-timeout=20",
            "--timeout=60",
            "-x", ARIA2_CONNECTIONS,
            "-s", ARIA2_CONNECTIONS,
            "-k", "1M",
            "-U", UA,
            "-d", out_dir,
            "-o", out_name,
            url,
        ],
        check=True,
    )


def download_with_wget(url, filename):
    subprocess.run(
        [
            "wget",
            "-q",
            "--max-redirect=10",
            "--timeout=120",
            "--tries=5",
            "-U", UA,
            url,
            "-O", filename,
        ],
        check=True,
    )


def download(url, filename):
    """
    Download binary APK using aria2c -> wget -> urllib.
    """
    if shutil.which("aria2c"):
        try:
            print(f"Downloading with aria2c (-x {ARIA2_CONNECTIONS} -s {ARIA2_CONNECTIONS})...")
            download_with_aria2c(url, filename)
            return "aria2c"
        except Exception as exc:
            print(f"aria2c failed ({exc}), falling back to wget...")
            for stale in (filename, f"{filename}.aria2"):
                if os.path.exists(stale):
                    try:
                        os.remove(stale)
                    except OSError:
                        pass

    if shutil.which("wget"):
        print("Downloading with wget...")
        download_with_wget(url, filename)
        return "wget"

    print("Downloading with urllib...")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=180) as resp, open(filename, "wb") as out:
        shutil.copyfileobj(resp, out)
    return "urllib"


def clean_url(url):
    if not url:
        return url

    return (
        url
        .replace("&amp;", "&")
        .replace("amp;", "")
        .strip()
    )


def absolute_url(url, base):
    url = clean_url(url)

    if not url:
        return None

    if url.startswith("http://") or url.startswith("https://"):
        return url

    if url.startswith("//"):
        return "https:" + url

    return urllib.parse.urljoin(base, url)


# ============================================================
# APKMIRROR PARSERS
# ============================================================

def find_download_button(html):
    """
    Find APKMirror downloadButton URL and inner text.
    """
    if not html:
        return None, ""

    patterns = [
        r'<a[^>]*class=["\'][^"\']*downloadButton[^"\']*["\'][^>]*href=["\']([^"\']+)["\'][^>]*>([\s\S]{0,300}?)</a>',
        r'<a[^>]*href=["\']([^"\']+)["\'][^>]*class=["\'][^"\']*downloadButton[^"\']*["\'][^>]*>([\s\S]{0,300}?)</a>',
    ]

    for pattern in patterns:
        match = re.search(pattern, html, re.IGNORECASE)
        if match and match.group(1):
            inner_text = re.sub(r"<[^>]+>", " ", match.group(2) or "")
            inner_text = " ".join(inner_text.split())
            return clean_url(match.group(1)), inner_text

    fallback = re.search(r'downloadButton[\s\S]{0,2000}?href=["\']([^"\']+)["\']', html, re.IGNORECASE)
    if fallback and fallback.group(1):
        return clean_url(fallback.group(1)), ""

    return None, ""


def is_bundle_button_text(button_text):
    return "bundle" in (button_text or "").lower()


def find_here(html):
    """
    Find final APKMirror 'here' download URL.
    """
    if not html:
        return None

    patterns = [
        r'href=["\']([^"\']+)["\'][^>]*>\s*here\s*<',
        r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>\s*here\s*</a>',
        r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>[\s\S]{0,300}?\bhere\b[\s\S]{0,300}?</a>',
    ]

    for pattern in patterns:
        match = re.search(pattern, html, re.IGNORECASE)
        if match and match.group(1):
            return clean_url(match.group(1))

    return None


# ============================================================
# FILE VALIDATION
# ============================================================

def check_file(filename):
    """
    Detect whether downloaded file is:
      - normal APK
      - APK bundle / split package
      - invalid
    """
    if not os.path.exists(filename):
        return "invalid"

    try:
        with zipfile.ZipFile(filename, "r") as zf:
            names = zf.namelist()
            if any(n == "base.apk" or n.startswith("splits/") or "split_config." in n for n in names):
                return "bundle"
            if "AndroidManifest.xml" in names:
                return "apk"
    except Exception as e:
        print(f"File check error: {e}")

    return "invalid"


def inspect_apk_abis(filename):
    """
    Return sorted list of ABI directories inside an APK (e.g. ['arm64-v8a']).
    """
    abis = set()
    try:
        with zipfile.ZipFile(filename, "r") as zf:
            for name in zf.namelist():
                if name.startswith("lib/"):
                    parts = name.split("/")
                    if len(parts) >= 3 and parts[1]:
                        abis.add(parts[1])
    except Exception:
        pass
    return sorted(abis)


def inspect_apkm_bundle(filename):
    """
    Validate a .apkm bundle archive and return (is_valid, has_arm64_split, apk_entries).
    """
    try:
        with zipfile.ZipFile(filename, "r") as zf:
            apk_entries = sorted(n for n in zf.namelist() if n.lower().endswith(".apk"))
            has_base = any(os.path.basename(n) == "base.apk" for n in apk_entries)
            has_arm64 = any("arm64" in os.path.basename(n).lower() for n in apk_entries)
            return has_base, has_arm64, apk_entries
    except Exception as e:
        print(f"Bundle check error: {e}")
        return False, False, []


def discover_candidates_from_release_page():
    """
    Parse the APKMirror release page to prioritize arm64-v8a variants.
    Priority order:
      - p0: standalone APK arm64-v8a nodpi
      - p1: standalone APK arm64-v8a
      - p2: BUNDLE (.apkm) arm64-v8a (only when ALLOW_BUNDLE=1)
      - p3: standalone APK multi-arch incl. arm64-v8a
      - p4: standalone APK universal
    Returns list of (relative_path, is_bundle) sorted by preference.
    """
    release_rel = f"google-inc/youtube/youtube-{V}-release/"
    release_url = f"{BASE}/apk/{release_rel}"

    print(f"Scanning release page for arm64-v8a variants (ALLOW_BUNDLE={ALLOW_BUNDLE}): {release_url}")
    html = fetch_html(release_url)
    if not html:
        print("Could not fetch release page; using fallback candidate list.")
        return []

    link_pattern = re.compile(
        rf'/apk/({re.escape(release_rel)}[^"\'\s?#]+-android-apk-download/)',
        re.IGNORECASE,
    )

    seen = set()
    scored = []

    for match in link_pattern.finditer(html):
        rel_path = match.group(1)
        if rel_path in seen:
            continue
        seen.add(rel_path)

        # Scope snippet strictly to the current table-row when present
        row_start = html.rfind("table-row", max(0, match.start() - 800), match.start())
        start = row_start if row_start != -1 else max(0, match.start() - 120)
        end = min(len(html), match.end() + 1800)
        next_row = html.find("table-row", match.end())
        if next_row != -1 and next_row < end:
            end = next_row
        snippet = html[start:end]
        snippet_text = " ".join(re.sub(r"<[^>]+>", " ", snippet).split()).lower()

        is_bundle = bool(re.search(r"\bbundle\b", snippet_text))
        has_arm64 = "arm64-v8a" in snippet_text or "arm64" in snippet_text
        has_other_abi = any(
            abi in snippet_text
            for abi in ("armeabi-v7a", "armeabi", "x86_64", "x86", "universal")
        )
        is_nodpi = "nodpi" in snippet_text

        if is_bundle:
            if ALLOW_BUNDLE and has_arm64 and not has_other_abi:
                score = 2
                label = "BUNDLE arm64-v8a"
            elif ALLOW_BUNDLE and has_arm64:
                score = 3
                label = "BUNDLE multi-arch incl. arm64-v8a"
            else:
                continue
        elif has_arm64 and not has_other_abi and is_nodpi:
            score = 0
            label = "APK arm64-v8a nodpi"
        elif has_arm64 and not has_other_abi:
            score = 1
            label = "APK arm64-v8a"
        elif has_arm64:
            score = 4
            label = "APK multi-arch incl. arm64-v8a"
        elif "universal" in snippet_text:
            score = 5
            label = "APK universal"
        else:
            continue

        scored.append((score, rel_path, is_bundle, label))

    scored.sort(key=lambda item: (item[0], item[1]))

    if scored:
        print(f"Found {len(scored)} candidate(s) (arm64-v8a priority):")
        for score, rel_path, _, label in scored:
            print(f"  [p{score} | {label}] {rel_path}")
    else:
        print("No candidates parsed from release page; using fallback list.")

    return [(rel_path, is_bundle) for _, rel_path, is_bundle, _ in scored]


# ============================================================
# CANDIDATE PROCESSOR
# ============================================================

def candidate(relative_path, number, total, expect_bundle=False):
    page = f"{BASE}/apk/{relative_path}"
    temp = f"youtube-{os.getpid()}-{number}.tmp"
    t0 = time.monotonic()

    kind_label = "BUNDLE arm64-v8a" if expect_bundle else "APK"
    print()
    print("======================================")
    print(f"CANDIDATE {number}/{total} ({kind_label})")
    print(page)
    print("======================================")

    try:
        # ----------------------------------------------------
        # STEP 1: APKMirror version page
        # ----------------------------------------------------

        html = fetch_html(page)

        if not html:
            raise Exception("Không tải được APKMirror page")

        # ----------------------------------------------------
        # STEP 2: Find download button
        # ----------------------------------------------------

        button, button_text = find_download_button(html)
        retry = 0

        while not button and retry < MAX_HTML_RETRIES:
            retry += 1
            print(f"Retry downloadButton {retry}/{MAX_HTML_RETRIES}...")
            sleep(2)
            html = fetch_html(page)
            button, button_text = find_download_button(html)

        if not button:
            raise Exception("Không tìm thấy downloadButton")

        if is_bundle_button_text(button_text) and not (ALLOW_BUNDLE and expect_bundle):
            print(f"Download button indicates bundle ('{button_text}') - skip before downloading.")
            return False

        download_page = absolute_url(button, page)

        if not download_page:
            raise Exception("Download page URL không hợp lệ")

        print()
        print(f"DOWNLOAD PAGE ({button_text or 'button'}):")
        print(download_page)

        # ----------------------------------------------------
        # STEP 3: Download page
        # ----------------------------------------------------

        html2 = fetch_html(download_page)

        if not html2:
            raise Exception("Không tải được download page")

        # ----------------------------------------------------
        # STEP 4: Find final download URL
        # ----------------------------------------------------

        real_url = find_here(html2)
        retry = 0

        while not real_url and retry < MAX_HTML_RETRIES:
            retry += 1
            print(f"Retry final URL {retry}/{MAX_HTML_RETRIES}...")
            sleep(2)
            html2 = fetch_html(download_page)
            real_url = find_here(html2)

        if not real_url:
            raise Exception("Không tìm thấy link here")

        real_url = absolute_url(real_url, download_page)

        if not real_url:
            raise Exception("Final download URL không hợp lệ")

        remote_name = peek_remote_filename(real_url)
        remote_lower = remote_name.lower()
        if remote_lower.endswith((".xapk", ".apks")):
            print(f"Remote filename is unsupported bundle ({remote_name}) - skip before downloading.")
            return False
        if remote_lower.endswith(".apkm") and not (ALLOW_BUNDLE and expect_bundle):
            print(f"Remote filename is bundle ({remote_name}) - skip before downloading.")
            return False

        print()
        print("REAL DOWNLOAD:")
        print(real_url)

        # ----------------------------------------------------
        # STEP 5: Download APK
        # ----------------------------------------------------

        for stale in (temp, f"{temp}.aria2"):
            if os.path.exists(stale):
                os.remove(stale)

        print()
        dl_start = time.monotonic()
        tool_used = download(real_url, temp)
        dl_sec = time.monotonic() - dl_start

        # ----------------------------------------------------
        # STEP 6: Validate file & ABI
        # ----------------------------------------------------

        file_type = check_file(temp)
        if file_type == "bundle":
            if not (ALLOW_BUNDLE and expect_bundle):
                print()
                print(f"FILE TYPE: bundle (via {tool_used} in {dl_sec:.1f}s)")
                print("Bundle detected - skip.")
                for stale in (temp, f"{temp}.aria2"):
                    if os.path.exists(stale):
                        os.remove(stale)
                return False

            has_base, has_arm64, apk_entries = inspect_apkm_bundle(temp)
            print()
            print(
                f"FILE TYPE: bundle | base={has_base} | arm64_split={has_arm64} "
                f"| splits={len(apk_entries)} (via {tool_used} in {dl_sec:.1f}s)"
            )

            if not has_base or not has_arm64:
                print("Bundle missing base.apk or arm64-v8a split - skip.")
                for stale in (temp, f"{temp}.aria2"):
                    if os.path.exists(stale):
                        os.remove(stale)
                return False

            base_stem, _ = os.path.splitext(output_filename)
            output = base_stem + ".apkm"
            out_parent = os.path.dirname(os.path.abspath(output))
            if out_parent:
                os.makedirs(out_parent, exist_ok=True)
            if os.path.exists(output):
                os.remove(output)
            shutil.move(temp, output)

            size_mb = os.path.getsize(output) / 1024 / 1024
            total_sec = time.monotonic() - t0
            speed_mb_s = (size_mb / dl_sec) if dl_sec > 0 else 0.0

            print()
            print("======================================")
            print("ARM64-V8A BUNDLE (.APKM) FOUND")
            print("======================================")
            print("FILE:", output)
            print("SIZE:", f"{size_mb:.2f} MB")
            print("SPLITS:", len(apk_entries))
            print("TIME:", f"dl={dl_sec:.1f}s ({speed_mb_s:.2f} MB/s) | total={total_sec:.1f}s")
            print()
            return True

        abis = inspect_apk_abis(temp) if file_type == "apk" else []

        print()
        print(f"FILE TYPE: {file_type} | ABIS: {', '.join(abis) if abis else 'unknown'} (via {tool_used} in {dl_sec:.1f}s)")

        if file_type != "apk":
            print("Invalid APK - skip.")
            for stale in (temp, f"{temp}.aria2"):
                if os.path.exists(stale):
                    os.remove(stale)
            return False

        if abis and "arm64-v8a" not in abis:
            print(f"Missing arm64-v8a ABI (found: {', '.join(abis)}) - skip.")
            for stale in (temp, f"{temp}.aria2"):
                if os.path.exists(stale):
                    os.remove(stale)
            return False

        if abis == ["arm64-v8a"]:
            found_label = "ARM64-V8A APK FOUND"
        else:
            found_label = "NORMAL APK FOUND (fallback multi-arch, contains arm64-v8a)"

        # ----------------------------------------------------
        # STEP 7: Move final APK
        # ----------------------------------------------------

        output = output_filename
        out_parent = os.path.dirname(os.path.abspath(output))
        if out_parent:
            os.makedirs(out_parent, exist_ok=True)

        if os.path.exists(output):
            os.remove(output)

        shutil.move(temp, output)

        size_mb = os.path.getsize(output) / 1024 / 1024
        total_sec = time.monotonic() - t0
        speed_mb_s = (size_mb / dl_sec) if dl_sec > 0 else 0.0

        print()
        print("======================================")
        print(found_label)
        print("======================================")
        print("FILE:", output)
        print("SIZE:", f"{size_mb:.2f} MB")
        print("ABIS:", ", ".join(abis) if abis else "unknown")
        print("TIME:", f"dl={dl_sec:.1f}s ({speed_mb_s:.2f} MB/s) | total={total_sec:.1f}s")
        print()

        return True

    except Exception as error:
        print()
        print(f"Candidate {number} failed: {error}")

        for stale in (temp, f"{temp}.aria2"):
            if os.path.exists(stale):
                try:
                    os.remove(stale)
                except OSError:
                    pass

        return False


# ============================================================
# MAIN
# ============================================================

def main():
    fallback_candidates = [
        f"google-inc/youtube/youtube-{V}-release/"
        f"youtube-{V}-2-android-apk-download/",

        f"google-inc/youtube/youtube-{V}-release/"
        f"youtube-{V}-android-apk-download/",

        f"google-inc/youtube/youtube-{V}-release/"
        f"youtube-{V}-3-android-apk-download/",

        f"google-inc/youtube/youtube-{V}-release/"
        f"youtube-{V}-4-android-apk-download/",
    ]

    print("======================================")
    print("YouTube APKMirror Downloader")
    print("======================================")
    print("VERSION:", version)
    print(f"ARCH: arm64-v8a priority (allow_bundle={ALLOW_BUNDLE}, fallback universal APK)")
    print(f"METHOD: curl/wget (HTML) + aria2c (APK, fallback wget/urllib) | aria2c={bool(shutil.which('aria2c'))}")
    print("======================================")

    candidates = discover_candidates_from_release_page()
    seen_paths = {p for p, _ in candidates}
    for path in fallback_candidates:
        if path not in seen_paths:
            candidates.append((path, False))
            seen_paths.add(path)

    total = len(candidates)
    for i, (path, is_bundle) in enumerate(candidates, start=1):
        if candidate(path, i, total, expect_bundle=is_bundle):
            return

    raise Exception(
        f"Không tìm thấy NORMAL APK hoặc BUNDLE arm64-v8a cho {version}"
    )


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    try:
        main()

    except KeyboardInterrupt:
        print()
        print("ERROR: Interrupted by user")
        sys.exit(130)

    except Exception as error:
        print()
        print("======================================")
        print("ERROR:", error)
        print("======================================")
        sys.exit(1)
