# 个人藏书

## 本地启动

在 macOS Apple Silicon 上使用原生 arm64 Python 3.10 或更新版本。

```sh
cd ~/Documents/project/personal-bookshelf
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m http.server 8000 --bind 127.0.0.1
```

打开 [本地书架](http://127.0.0.1:8000/)。网页从 `books.json` 读取数据，`books.md` 也由同一份数据生成。手动编辑数据后运行 `python bookshelf.py build` 更新 Markdown。

## 批量采集

```sh
source .venv/bin/activate
python bookshelf.py collect
python bookshelf.py collect 9787312031311 9787040604214
python bookshelf.py collect --refresh --attempts 3
```

默认从 `books.json` 读取整份藏书目录。JSON 缺失时从 `books.md` 导入书目。批量输入的 ISBN 会规范化、校验和去重。命令打开独立的 Chromium 浏览器配置，登录状态保存在本地 `.bookshelf/chromium/`。检测到登录或验证码时，请在 Chromium 中处理，然后回终端按回车。使用 `--headless` 时，遇到需要人工处理的页面会记录进度并退出。

每本书的采集状态保存在 `.bookshelf/checkpoint.json`。直接重跑会处理失败或未完成的书目，`--refresh` 会重新核对已完成的 ISBN。若详情 ISBN 或明确标注的版次、册别不符，该候选页面会被跳过。已有字段保留在原位置，详情页来源和差异记录在 `douban` 字段中。已匹配详情页但封面失败的书籍也会保存信息，下次从已核对的详情页继续补采封面。登录状态和进度文件留在本机。

## GitHub Pages

在仓库 **Settings → Pages → Build and deployment → Source** 选择 **GitHub Actions**。推送到 `main` 或手动运行 **Deploy bookshelf to GitHub Pages** 工作流即可发布。

- [线上书架](https://liusally1314.github.io/personal-bookshelf/)
- [部署记录](https://github.com/LiuSally1314/personal-bookshelf/actions/workflows/pages.yml)
