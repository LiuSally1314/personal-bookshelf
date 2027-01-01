"""Maintain the local catalog and collect ISBN-matched Douban records."""

import argparse
import fcntl
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import unicodedata
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.parse import urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / ".bookshelf"
CATALOG = ROOT / "books.json"
MARKDOWN = ROOT / "books.md"
SEARCH = "https://search.douban.com/book/subject_search"
SUBJECT = re.compile(r"https://book\.douban\.com/subject/\d+/?")
FIELDS = {
    "title": "书名", "isbn": "ISBN", "author": "作者", "publisher": "出版社",
    "published": "出版日期", "edition": "版次", "pages": "页数", "price": "定价",
    "category": "分类", "description": "简介", "contents": "目录", "verification": "核验状态",
}


class CollectionError(Exception):
    pass


class HumanRequired(CollectionError):
    pass


def write(path, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        filename = Path(temporary.name)
        try:
            temporary.write(data)
            temporary.close()
            os.replace(filename, path)
        finally:
            filename.unlink(missing_ok=True)


def save_json(path, value):
    write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def isbn_key(raw):
    value = re.sub(r"[\s-]", "", raw).upper()
    if re.fullmatch(r"97[89]\d{10}", value):
        check = sum(int(n) * (1 if i % 2 == 0 else 3) for i, n in enumerate(value))
        if check % 10 == 0:
            return value
    if re.fullmatch(r"\d{9}[\dX]", value):
        check = sum((10 if n == "X" else int(n)) * (10 - i) for i, n in enumerate(value))
        if check % 11 == 0:
            prefix = "978" + value[:9]
            total = sum(int(n) * (1 if i % 2 == 0 else 3) for i, n in enumerate(prefix))
            return prefix + str(-total % 10)
    raise ValueError(f"ISBN 无效：{raw}")


def load_catalog():
    if CATALOG.exists():
        books = json.loads(CATALOG.read_text())
    else:
        books = []
        markdown = MARKDOWN.read_text()
        for row in markdown.splitlines():
            cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
            if len(cells) >= 3 and cells[0].isdigit():
                keys = ("title", "isbn", "author", "publisher", "price")
                books.append({"id": int(cells[0]), **dict(zip(keys, cells[1:6]))})
        if not books:
            for match in re.finditer(r"^\|([^|]*)\|\[(.+?)\]\(#isbn-\d+\)\|(\d{13})\|([^|]*)\|([^|]*)\|$", markdown, re.M):
                cover, title, isbn, author, category = match.groups()
                image = re.fullmatch(r"!\[封面\]\((covers/[\w.-]+)\)", cover)
                books.append({"id": len(books) + 1, "isbn": isbn, "title": title,
                              "author": author, "category": category,
                              "cover": image.group(1) if image else None})
        if not books:
            raise ValueError("Markdown 中没有可读取的藏书记录")
    keys = [isbn_key(book["isbn"]) for book in books]
    if len(keys) != len(set(keys)):
        raise ValueError("目录含有重复 ISBN，请先合并重复记录")
    return dict(zip(keys, books))


def local_cover(book):
    value = book.get("cover")
    if not isinstance(value, str) or not re.fullmatch(r"covers/[\w.-]+", value):
        return ""
    return value if (ROOT / value).is_file() else ""


def markdown_text(value):
    value = "" if value is None else str(value)
    value = re.sub(r"([\\`*_[\]<>|])", r"\\\1", value)
    return " ".join(value.splitlines())


def render(books):
    lines = ["# 个人藏书", "", f"共 {len(books)} 本。", "",
             "|封面|书名|ISBN|作者|分类|", "|---|---|---|---|---|"]
    for isbn, book in books.items():
        cover = local_cover(book)
        image = f"![封面]({cover})" if cover else ""
        title = markdown_text(book.get("title") or "书名待补充")
        lines.append("|" + "|".join(
            [image, f"[{title}](#isbn-{isbn})", isbn, markdown_text(book.get("author")),
             markdown_text(book.get("category"))]
        ) + "|")
    for isbn, book in books.items():
        lines.extend(["", f'<a id="isbn-{isbn}"></a>', "", f'## {markdown_text(book.get("title") or isbn)}', ""])
        for key, label in FIELDS.items():
            if key not in {"title", "description", "contents"} and book.get(key) not in (None, ""):
                lines.append(f"- {label}：{markdown_text(book[key])}")
        source = book.get("douban", {})
        if SUBJECT.fullmatch(source.get("url", "")):
            lines.append(f'- [豆瓣图书详情]({source["url"]})')
            for key, value in source.get("differences", {}).items():
                lines.append(f"- 豆瓣{FIELDS[key]}：{markdown_text(value)}")
        for key in ("description", "contents"):
            if book.get(key):
                lines.extend(["", f"### {FIELDS[key]}", "",
                              "<br>\n".join(markdown_text(line) for line in book[key].splitlines())])
    write(MARKDOWN, "\n".join(lines) + "\n")


def persist(books):
    save_json(CATALOG, list(books.values()))
    render(books)


def challenge(page):
    host = urlsplit(page.url).hostname
    return (host in {"accounts.douban.com", "sec.douban.com"} or
            bool(re.search("验证码|安全验证|异常请求|登录豆瓣", page.title())) or
            page.locator('input[name="captcha-solution"], iframe[src*="captcha"], #captcha_image, #tcaptcha_iframe').first.is_visible())


def allow_human(page, response, headless):
    if challenge(page):
        if headless:
            raise HumanRequired("检测到登录或验证码，请使用有界面模式继续")
        while challenge(page):
            try:
                input("请在 Chromium 窗口完成登录或验证码，再按回车。Ctrl+C 可暂停本批次。")
            except EOFError:
                raise HumanRequired("请在交互式终端运行采集命令") from None
        return
    if response and response.status >= 400:
        raise CollectionError(f"HTTP {response.status}：{page.url}")


def search_results(page, isbn, headless):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    url = f"{SEARCH}?{urlencode({'search_text': isbn, 'cat': 1001})}"
    response = page.goto(url, wait_until="domcontentloaded")
    allow_human(page, response, headless)
    if urlsplit(page.url).hostname != "search.douban.com":
        response = page.goto(url, wait_until="domcontentloaded")
        allow_human(page, response, headless)
    ready = """() => window.__DATA__?.items || document.querySelector(
        '#root a[href*="book.douban.com/subject/"], #root .no-result, #root .no-results')"""
    try:
        page.wait_for_function(ready, timeout=5000)
    except PlaywrightTimeout:
        allow_human(page, None, headless)
        form = page.locator('form[action*="subject_search"]').first
        if not form.is_visible():
            raise CollectionError("搜索页未出现结果或搜索表单") from None
        form.locator('[name="search_text"]').fill(isbn)
        form.locator('[type="submit"]').click()
        page.wait_for_load_state("domcontentloaded")
        allow_human(page, None, headless)
        page.wait_for_function(ready, timeout=12000)
    try:
        page.locator('#root a[href*="book.douban.com/subject/"], #root .no-result, #root .no-results').first.wait_for(timeout=3000)
    except PlaywrightTimeout:
        allow_human(page, None, headless)
    urls = page.evaluate("""() => [
        ...Array.from(document.querySelectorAll('#root a[href*="book.douban.com/subject/"]'), a => a.href),
        ...(window.__DATA__?.items || []).map(item => item.url)
    ]""")
    return list(dict.fromkeys(url.rstrip("/") + "/" for url in urls if url and SUBJECT.fullmatch(url)))


DETAIL = """() => {
    const fields = {};
    const info = document.querySelector('#info');
    for (const label of info.querySelectorAll('.pl')) {
        const name = label.textContent.trim().replace(/[:：]$/, '');
        let node = label.nextSibling;
        let value = '';
        while (node && !['BR', 'DIV'].includes(node.nodeName) && !node.classList?.contains('pl')) {
            value += node.textContent;
            node = node.nextSibling;
        }
        fields[name] = (value.trim() || (label.parentElement !== info
            ? label.parentElement.textContent.replace(label.textContent, '').trim() : ''))
            .replace(/^[:：]\\s*/, '').replace(/\\s+/g, ' ');
    }
    const text = selector => {
        const element = document.querySelector(selector);
        if (!element) return '';
        const copy = element.cloneNode(true);
        copy.querySelectorAll('a[href^="javascript:"]').forEach(a => a.remove());
        copy.querySelectorAll('br, p + p, p + div, div + p').forEach(node => {
            if (node.nodeName === 'BR') node.replaceWith('\\n');
            else node.before('\\n');
        });
        return copy.textContent.split('\\n').map(line => line.trim())
            .filter(line => line && !/^[·.()（）\\s]+$/.test(line)).join('\\n');
    };
    return {
        fields, title: document.querySelector('h1 [property="v:itemreviewed"], h1 span')?.textContent.trim(),
        subtitle: document.querySelector('#wrapper [property="v:subtitle"]')?.textContent.trim(),
        description: text('#link-report .all.hidden .intro, #link-report .all .intro') ||
            text('#link-report .intro'),
        contents: text('[id^="dir_"][id$="_full"]') || text('[id^="dir_"][id$="_short"]'),
        covers: Array.from(document.querySelectorAll('#mainpic a.nbg[href], #mainpic img[src]'),
                           node => node.href || node.src)
    };
}"""


def qualifiers(title, pattern):
    return {unicodedata.normalize("NFKC", match).translate(str.maketrans("一二三四五六七八九", "123456789"))
            for match in re.findall(pattern, title or "")}


def matched_details(page, isbn, book, headless):
    previous = book.get("douban", {}).get("url", "")
    def candidates():
        if SUBJECT.fullmatch(previous):
            yield previous
        yield from (url for url in search_results(page, isbn, headless) if url != previous)
    rejected = []
    for url in candidates():
        response = page.goto(url, wait_until="domcontentloaded")
        allow_human(page, response, headless)
        if not SUBJECT.fullmatch(page.url):
            response = page.goto(url, wait_until="domcontentloaded")
            allow_human(page, response, headless)
        if not SUBJECT.fullmatch(page.url):
            rejected.append("详情页跳转")
            continue
        page.locator("#info").wait_for(timeout=12000)
        detail = page.evaluate(DETAIL)
        fields = detail["fields"]
        try:
            actual = isbn_key(fields.get("ISBN", ""))
        except ValueError:
            actual = ""
        if actual != isbn:
            rejected.append(f'详情 ISBN {fields.get("ISBN") or "缺失"}')
            continue
        title = detail.get("title") or ""
        subtitle = fields.get("副标题") or detail.get("subtitle") or ""
        edition = fields.get("版次") or fields.get("版本") or ""
        combined = " ".join([title, subtitle, edition])
        for pattern in (r"([上中下])册", r"第\s*([0-9０-９一二三四五六七八九十]+)\s*版"):
            expected = qualifiers(book.get("title"), pattern)
            observed = qualifiers(combined, pattern)
            if expected and observed and expected != observed:
                break
        else:
            if not edition:
                edition = next(iter(re.findall(r"第\s*[0-9０-９一二三四五六七八九十]+\s*版", combined)), "")
            originals = []
            if response and response.ok:
                originals = page.evaluate("""markup => {
                    const html = new DOMParser().parseFromString(markup, 'text/html');
                    return Array.from(html.querySelectorAll('#mainpic a.nbg[href], #mainpic img[src]'),
                                      node => node.getAttribute('href') || node.getAttribute('src'));
                }""", response.text())
            return {
                "title": f"{title}：{subtitle}" if title and subtitle and subtitle not in title else title or subtitle,
                "author": fields.get("作者"), "publisher": fields.get("出版社"),
                "published": fields.get("出版时间") or fields.get("出版年") or fields.get("出版日期"),
                "edition": edition, "pages": fields.get("页数"), "price": fields.get("定价"),
                "description": detail.get("description"), "contents": detail.get("contents"),
            }, page.url, list(dict.fromkeys(originals + detail["covers"]))
        rejected.append(f"版次或册别冲突：{combined}")
    raise CollectionError("；".join(rejected) or "豆瓣没有返回图书搜索结果")


def verified_image(data):
    from PIL import Image
    with Image.open(BytesIO(data)) as image:
        kind = image.format
        image.verify()
    with Image.open(BytesIO(data)) as image:
        image.load()
        if min(image.size) < 60 or kind not in {"JPEG", "PNG", "WEBP", "GIF"}:
            raise ValueError(f"封面格式或尺寸无效：{kind} {image.size}")
    return "jpg" if kind == "JPEG" else kind.lower()


def valid_cover(book):
    cover = local_cover(book)
    if not cover:
        return False
    try:
        verified_image((ROOT / cover).read_bytes())
    except (OSError, ValueError, SyntaxError):
        return False
    return True


def download_cover(page, isbn, urls):
    errors = []
    for url in urls:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not (parsed.hostname or "").endswith(".doubanio.com")
                or not re.search(r"/s\d+\.(?:jpe?g|png|webp|gif)$", parsed.path, re.I)):
            continue
        try:
            with NamedTemporaryFile() as temporary:
                result = subprocess.run(
                    ["curl", "--silent", "--show-error", "--fail", "--proto", "=https",
                     "--max-time", "15", "--max-filesize", "10485760", "--referer", page.url,
                     "--output", temporary.name, "--write-out", "%{content_type}", "--", url],
                    capture_output=True, timeout=17, check=True,
                )
                if not result.stdout.startswith(b"image/"):
                    raise CollectionError("封面请求未返回图片")
                data = temporary.read()
                extension = verified_image(data)
        except subprocess.CalledProcessError as exc:
            errors.append(exc.stderr.decode("utf-8", errors="replace").strip())
            continue
        except (CollectionError, subprocess.TimeoutExpired, OSError, ValueError, SyntaxError) as exc:
            errors.append(str(exc).splitlines()[0])
            continue
        path = f"covers/{isbn}.{extension}"
        (ROOT / "covers").mkdir(exist_ok=True)
        write(ROOT / path, data)
        return path, url
    raise CollectionError("；".join(dict.fromkeys(errors)) or "详情页未提供可验证的图书封面")


def normalize(value, key):
    text = unicodedata.normalize("NFKC", str(value)).replace(" ", "")
    if key == "price":
        amount = re.fullmatch(r"(?:¥|CNY|RMB)?(\d+(?:\.\d+)?)(?:元)?", text, re.I)
        if amount:
            from decimal import Decimal
            return Decimal(amount.group(1))
    return text


def preserve(book, details, source):
    previous = book.get("douban", {})
    differences = dict(previous.get("differences", {})) if previous.get("url") == source else {}
    for key, value in details.items():
        if value in (None, ""):
            continue
        if book.get(key) in (None, ""):
            book[key] = value
        elif normalize(book[key], key) != normalize(value, key):
            differences[key] = value
        else:
            differences.pop(key, None)
    book["douban"] = {"url": source, "differences": differences}
    if previous.get("url") == source and previous.get("cover_url"):
        book["douban"]["cover_url"] = previous["cover_url"]
    book["verification"] = "豆瓣详情 ISBN 已核对"


def collect(args, books):
    from playwright.sync_api import Error as PlaywrightError, sync_playwright
    checkpoint = LOCAL / "checkpoint.json"
    state = json.loads(checkpoint.read_text()) if checkpoint.exists() else {}
    selected = dict.fromkeys(isbn_key(isbn) for isbn in args.isbns) if args.isbns else books
    pending = [isbn for isbn in selected if args.refresh or
               not (state.get(isbn, {}).get("status") == "complete" and isbn in books
                    and books[isbn].get("douban") and valid_cover(books[isbn]))]
    if not pending:
        print("所选 ISBN 已完成采集")
        return 0
    failures = 0
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(LOCAL / "chromium"), headless=args.headless)
        interrupted = False
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(25000)
            for isbn in pending:
                book = books.get(isbn, {"id": max((b["id"] for b in books.values()), default=0) + 1, "isbn": isbn})
                error = ""
                for attempt in range(1, args.attempts + 1):
                    print(f"{isbn} 尝试 {attempt}/{args.attempts}", flush=True)
                    try:
                        details, source, cover_urls = matched_details(page, isbn, book, args.headless)
                        preserve(book, details, source)
                        books[isbn] = book
                        persist(books)
                        if not valid_cover(book):
                            book["cover"], book["douban"]["cover_url"] = download_cover(page, isbn, cover_urls)
                            persist(books)
                        error = ""
                        break
                    except HumanRequired as exc:
                        print(f"{isbn} 暂停：{exc}", flush=True)
                        state[isbn] = {"status": "paused", "error": str(exc)}
                        save_json(checkpoint, state)
                        return 2
                    except (CollectionError, PlaywrightError, OSError, ValueError) as exc:
                        error = str(exc).splitlines()[0]
                        print(f"{isbn} {error}", flush=True)
                        if attempt < args.attempts:
                            sleep(min(2 ** attempt, 15))
                failures += bool(error)
                state[isbn] = {"status": "failed", "error": error} if error else {"status": "complete"}
                save_json(checkpoint, state)
                print(f"{isbn} {'待重试' if error else '信息与封面已验收'}", flush=True)
                sleep(1)
        except KeyboardInterrupt:
            interrupted = True
            raise
        finally:
            try:
                context.close()
            except Exception:
                if not interrupted:
                    raise
    print(f"所选 {len(selected)} 本，新处理 {len(pending)} 本，待重试 {failures} 本")
    return int(bool(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="从结构化数据更新 Markdown")
    batch = commands.add_parser("collect", help="采集指定 ISBN，默认读取目录中的全部 ISBN")
    batch.add_argument("isbns", nargs="*")
    batch.add_argument("--attempts", type=int, choices=range(1, 6), default=2)
    batch.add_argument("--refresh", action="store_true")
    batch.add_argument("--headless", action="store_true", help="检测到登录或验证码时保存进度并退出")
    args = parser.parse_args()
    LOCAL.mkdir(exist_ok=True)
    with (LOCAL / "catalog.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(2, "已有藏书命令正在运行\n")
        try:
            books = load_catalog()
            persist(books)
            return collect(args, books) if args.command == "collect" else 0
        except KeyboardInterrupt:
            parser.exit(130, "\n已暂停，重新运行可继续采集。\n")
        except (OSError, ValueError) as exc:
            parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
