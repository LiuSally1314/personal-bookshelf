const query = document.querySelector("#query");
const category = document.querySelector("#category");
const shelf = document.querySelector("#shelf");
const status = document.querySelector("#status");
const dialog = document.querySelector("#details");
const details = document.querySelector("#book-details");
const fields = {
  title: "书名", isbn: "ISBN", author: "作者", publisher: "出版社",
  published: "出版日期", edition: "版次", pages: "页数", price: "定价",
  category: "分类", verification: "核验状态"
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function cover(book) {
  const frame = element("span", "封面待补充", "cover");
  if (/^covers\/[\w.-]+$/.test(book.cover ?? "")) {
    const image = new Image();
    image.alt = book.title ?? "";
    image.loading = "lazy";
    image.addEventListener("error", () => { frame.textContent = "封面暂不可用"; });
    image.src = book.cover;
    frame.replaceChildren(image);
  }
  return frame;
}

function showDetails(book) {
  const title = element("h2", book.title || book.isbn);
  title.id = "book-title";
  const metadata = element("dl");
  for (const [key, label] of Object.entries(fields)) {
    const value = book[key];
    if (key === "title" || value == null || value === "") continue;
    metadata.append(element("dt", label), element("dd", key === "price" && typeof value === "number" ? `¥${value.toFixed(2)}` : value));
  }
  details.replaceChildren(title, cover(book), metadata);
  if (/^https:\/\/book\.douban\.com\/subject\/\d+\/?$/.test(book.douban?.url ?? "")) {
    const source = element("a", "豆瓣图书详情");
    source.href = book.douban.url;
    details.append(source);
    const differences = Object.entries(book.douban.differences ?? {});
    if (differences.length) {
      const list = element("dl");
      for (const [key, value] of differences) {
        list.append(element("dt", fields[key] || { description: "简介", contents: "目录" }[key]), element("dd", value, "book-text"));
      }
      details.append(element("h3", "豆瓣来源的字段差异"), list);
    }
  }
  for (const [key, label] of [["description", "简介"], ["contents", "目录"]]) {
    if (book[key]) details.append(element("h3", label), element("p", book[key], "book-text"));
  }
  dialog.showModal();
}

function init(books) {
  for (const name of [...new Set(books.map(book => book.category).filter(Boolean))].sort()) {
    category.add(new Option(name, name));
  }

  function render() {
    const words = query.value.trim().toLowerCase().split(/\s+/);
    const visible = books.filter(book => {
      const search = [book.title, book.author, book.publisher, book.isbn, book.douban?.differences?.title].join(" ").toLowerCase();
      return (!category.value || book.category === category.value) && words.every(word => search.includes(word));
    });
    status.textContent = visible.length ? `显示 ${visible.length} 本，共 ${books.length} 本` : "没有符合条件的书籍";
    shelf.replaceChildren(...visible.map(book => {
      const button = element("button", null, "card");
      button.type = "button";
      button.append(cover(book), element("strong", book.title || book.isbn));
      if (book.author) button.append(element("span", book.author, "byline"));
      button.addEventListener("click", () => showDetails(book));
      return button;
    }));
  }

  query.addEventListener("input", render);
  category.addEventListener("change", render);
  render();
}

fetch("books.json")
  .then(response => {
    if (!response.ok) throw new Error(response.status);
    return response.json();
  })
  .then(init)
  .catch(() => { status.textContent = "目录加载失败。请通过本地 HTTP 服务或 GitHub Pages 打开。"; });
