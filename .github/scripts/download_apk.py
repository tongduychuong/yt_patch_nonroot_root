import os
import sys
import subprocess
import shutil
import tempfile
import urllib.parse
import time
import re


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


# ============================================================
# HELPERS
# ============================================================

def sleep(sec):
    time.sleep(sec)


def fetch_html(url, referer=None):
    """
    Download HTML page with aria2c and return it as text.
    """
    temp_dir = tempfile.mkdtemp(prefix="aria2c_html_")
    temp_name = "page.html"
    temp_path = os.path.join(temp_dir, temp_name)

    cmd = [
        "aria2c",
        "--console-log-level=error",
        "--summary-interval=0",
        "--download-result=hide",
        "--allow-overwrite=true",
        "--auto-file-renaming=false",
        "--file-allocation=none",
        "--follow-metalink=false",
        "-x",
        "1",
        "-s",
        "1",
        "--max-tries=3",
        "--retry-wait=2",
        "--timeout=60",
        "--connect-timeout=30",
        "--header=Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "--header=Accept-Language: en-US,en;q=0.9",
        "-U",
        UA,
        "-d",
        temp_dir,
        "-o",
        temp_name,
    ]
    if referer:
        cmd.extend(["--referer", referer])
    cmd.append(url)

    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )

        if result.returncode != 0:
            details = "\n".join(
                part.strip()
                for part in (result.stderr, result.stdout)
                if part and part.strip()
            )
            print(f"aria2c failed (exit code {result.returncode}): {details or 'no output'}")
            return ""

        if not os.path.exists(temp_path):
            print("aria2c error: output file was not created")
            return ""

        with open(temp_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()

    except Exception as e:
        print(f"aria2c error: {e}")
        return ""

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def download(url, filename, referer=None):
    """
    Download binary APK with aria2c (falls back to single connection if blocked).
    """
    abs_path = os.path.abspath(filename)
    out_dir = os.path.dirname(abs_path)
    out_name = os.path.basename(abs_path)

    os.makedirs(out_dir, exist_ok=True)

    base_cmd = [
        "aria2c",
        "--continue=true",
        "--allow-overwrite=true",
        "--auto-file-renaming=false",
        "--file-allocation=none",
        "--follow-metalink=false",
        "--max-tries=5",
        "--retry-wait=2",
        "--timeout=180",
        "--connect-timeout=30",
        "--summary-interval=0",
        "--console-log-level=warn",
        "-U",
        UA,
        "-d",
        out_dir,
        "-o",
        out_name,
    ]
    if referer:
        base_cmd.extend(["--referer", referer])

    multi_cmd = base_cmd + ["-x", "4", "-s", "4", "-k", "1M", url]
    try:
        subprocess.run(multi_cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"aria2c multi-connection failed (exit code {e.returncode}), retrying single connection...")
        if os.path.exists(abs_path):
            try:
                os.remove(abs_path)
            except Exception:
                pass
        aria2_ctrl = abs_path + ".aria2"
        if os.path.exists(aria2_ctrl):
            try:
                os.remove(aria2_ctrl)
            except Exception:
                pass
        single_cmd = base_cmd + ["-x", "1", "-s", "1", url]
        subprocess.run(single_cmd, check=True)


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
    Find APKMirror downloadButton URL.

    Fixed regex quoting issue that caused:
    SyntaxError: unexpected character after line continuation character
    """

    if not html:
        return None

    patterns = [
        r'downloadButton[\s\S]{0,2000}?href=["\']([^"\']+)["\']',

        r'<a[^>]*'
        r'class=["\'][^"\']*downloadButton[^"\']*["\']'
        r'[^>]*href=["\']([^"\']+)["\']',

        r'<a[^>]*'
        r'href=["\']([^"\']+)["\']'
        r'[^>]*class=["\'][^"\']*downloadButton[^"\']*["\']',
    ]

    for pattern in patterns:
        match = re.search(pattern, html, re.IGNORECASE)

        if match:
            url = match.group(1)

            if url:
                return clean_url(url)

    return None


def find_here(html):
    """
    Find final APKMirror 'here' download URL.
    """

    if not html:
        return None

    patterns = [
        r'href=["\']([^"\']+)["\'][^>]*>\s*here\s*<',

        r'<a[^>]+'
        r'href=["\']([^"\']+)["\']'
        r'[^>]*>\s*here\s*</a>',

        r'<a[^>]+'
        r'href=["\']([^"\']+)["\']'
        r'[^>]*>[\s\S]{0,300}?'
        r'\bhere\b'
        r'[\s\S]{0,300}?</a>',
    ]

    for pattern in patterns:
        match = re.search(pattern, html, re.IGNORECASE)

        if match:
            url = match.group(1)

            if url:
                return clean_url(url)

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
        result = subprocess.run(
            [
                "unzip",
                "-l",
                filename
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore"
        )

        out = result.stdout

        if result.returncode != 0:
            return "invalid"

        # APK bundle / split package indicators
        if (
            "base.apk" in out
            or "splits/" in out
            or "split_config." in out
        ):
            return "bundle"

        # Normal APK
        if "AndroidManifest.xml" in out:
            return "apk"

    except Exception as e:
        print(f"File check error: {e}")

    return "invalid"


# ============================================================
# CANDIDATE PROCESSOR
# ============================================================

def candidate(relative_path, number):
    page = f"{BASE}/apk/{relative_path}"
    temp = f"youtube-{number}.tmp"

    print()
    print("======================================")
    print(f"CANDIDATE {number}/4")
    print(page)
    print("======================================")

    try:
        # ----------------------------------------------------
        # STEP 1: APKMirror version page
        # ----------------------------------------------------

        html = fetch_html(page)

        if not html:
            raise Exception("Không tải được APKMirror page")

        print()
        print("Waiting 15 seconds for downloadButton...")

        for i in range(15, 0, -1):
            sys.stdout.write(f"\rWaiting {i}s...")
            sys.stdout.flush()
            sleep(1)

        print()

        # ----------------------------------------------------
        # STEP 2: Find download button
        # ----------------------------------------------------

        button = find_download_button(html)

        retry = 0

        while not button and retry < 15:
            retry += 1

            print(f"Retry downloadButton {retry}/15...")

            sleep(1)

            html = fetch_html(page)

            button = find_download_button(html)

        if not button:
            raise Exception("Không tìm thấy downloadButton")

        download_page = absolute_url(button, page)

        if not download_page:
            raise Exception("Download page URL không hợp lệ")

        print()
        print("DOWNLOAD PAGE:")
        print(download_page)

        # ----------------------------------------------------
        # STEP 3: Download page
        # ----------------------------------------------------

        html2 = fetch_html(download_page, referer=page)

        if not html2:
            raise Exception("Không tải được download page")

        print()
        print("Waiting 15 seconds for 'here'...")

        for i in range(15, 0, -1):
            sys.stdout.write(f"\rWaiting {i}s...")
            sys.stdout.flush()
            sleep(1)

        print()

        # ----------------------------------------------------
        # STEP 4: Find final download URL
        # ----------------------------------------------------

        real_url = find_here(html2)

        retry = 0

        while not real_url and retry < 15:
            retry += 1

            print(f"Retry final URL {retry}/15...")

            sleep(1)

            html2 = fetch_html(download_page, referer=page)

            real_url = find_here(html2)

        if not real_url:
            raise Exception("Không tìm thấy link here")

        real_url = absolute_url(real_url, download_page)

        if not real_url:
            raise Exception("Final download URL không hợp lệ")

        print()
        print("REAL DOWNLOAD:")
        print(real_url)

        # ----------------------------------------------------
        # STEP 5: Download APK
        # ----------------------------------------------------

        if os.path.exists(temp):
            os.remove(temp)

        print()
        print("Downloading APK...")

        download(real_url, temp, referer=download_page)

        # ----------------------------------------------------
        # STEP 6: Validate file
        # ----------------------------------------------------

        file_type = check_file(temp)

        print()
        print("FILE TYPE:", file_type)

        if file_type == "bundle":
            print("Bundle detected - skip.")

            if os.path.exists(temp):
                os.remove(temp)

            return False

        if file_type != "apk":
            print("Invalid APK - skip.")

            if os.path.exists(temp):
                os.remove(temp)

            return False

        # ----------------------------------------------------
        # STEP 7: Move final APK
        # ----------------------------------------------------

        output = output_filename

        if os.path.exists(output):
            os.remove(output)

        shutil.move(temp, output)

        size_mb = os.path.getsize(output) / 1024 / 1024

        print()
        print("======================================")
        print("NORMAL APK FOUND")
        print("======================================")
        print("FILE:", output)
        print("SIZE:", f"{size_mb:.2f} MB")
        print()

        return True

    except Exception as error:

        print()
        print(f"Candidate {number} failed: {error}")

        if os.path.exists(temp):
            try:
                os.remove(temp)
            except Exception:
                pass

        return False


# ============================================================
# MAIN
# ============================================================

def main():

    candidates = [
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
    print("METHOD: aria2c")
    print("======================================")

    for i, path in enumerate(candidates, start=1):

        if candidate(path, i):
            return

    raise Exception(
        f"Không tìm thấy NORMAL APK cho {version}"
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
