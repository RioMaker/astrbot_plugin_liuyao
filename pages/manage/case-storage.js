const COLORS = ["#22866d", "#ae6532", "#5082bd", "#9465a5", "#c39225", "#ae5675", "#468f9a", "#728544", "#88939b"];

function size(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), 3);
  return `${(bytes / 1024 ** index).toLocaleString("zh-CN", { maximumFractionDigits: 2 })} ${["B", "KiB", "MiB", "GiB"][index]}`;
}

function percent(bytes, total) {
  const value = total ? bytes / total : 0;
  if (value > 0 && value < 0.0001) return "<0.01%";
  return value.toLocaleString("zh-CN", { style: "percent", maximumFractionDigits: 2 });
}

export function mountCaseStorage(bridge, node, number) {
  const $ = (key) => document.getElementById(`storage-${key}`);
  let active = false, page = 1, pages = 1, generation = 0;

  function swatch(color) {
    const icon = node("span", "", "storage-swatch");
    icon.style.backgroundColor = COLORS[color];
    icon.setAttribute("aria-hidden", "true");
    return icon;
  }

  function render(data) {
    const total = data.total_bytes;
    page = data.page;
    pages = data.pages;
    $("total").textContent = size(total);
    $("library").textContent = size(data.library_bytes);
    $("chats").textContent = size(data.chat_bytes);
    $("case-count").textContent = `${number(data.case_count)} 条卦例`;
    $("chat-count").textContent = `${number(data.chat_count)} 段对话`;
    $("visual").hidden = !total;
    $("page").textContent = `${page} / ${pages}`;
    $("prev").disabled = page <= 1;
    $("next").disabled = page >= pages;
    $("bar").replaceChildren(...data.segments.map((row) => {
      const segment = swatch(row.color);
      segment.style.flexGrow = String(row.bytes);
      segment.title = `${row.label} · ${percent(row.bytes, total)}`;
      return segment;
    }));
    $("legend").replaceChildren(...data.segments.map((row) => {
      const item = node("li");
      item.append(swatch(row.color), node("span", row.label), node("strong", percent(row.bytes, total)));
      return item;
    }));
    $("rows").replaceChildren(...data.items.map((row) => {
      const tr = node("tr"), label = node("td"), name = node("span", "", "storage-row-label");
      name.append(swatch(row.color), node("span", row.label));
      label.append(name);
      tr.append(label, node("td", `${number(row.cases)} / ${number(row.chats)}`), node("td", size(row.bytes)), node("td", percent(row.bytes, total)));
      return tr;
    }));
    $("result").hidden = false;
  }

  async function load() {
    const current = ++generation;
    $("status").textContent = "正在计算存储占比…";
    $("status").classList.remove("error");
    try {
      const data = await bridge.apiGet("manage/case-storage", { view: $("view").value, page });
      if (!active || current !== generation) return;
      render(data);
      $("status").textContent = data.total_bytes ? "" : "当前卦例库没有数据。";
    } catch (error) {
      if (active && current === generation) {
        $("result").hidden = true;
        $("status").textContent = error.message || "读取存储统计失败，请刷新后重试。";
        $("status").classList.add("error");
      }
    }
  }

  $("view").addEventListener("change", () => { page = 1; $("result").hidden = true; load(); });
  $("refresh").addEventListener("click", load);
  $("prev").addEventListener("click", () => { if (page > 1) { page--; load(); } });
  $("next").addEventListener("click", () => { if (page < pages) { page++; load(); } });
  return { setActive(value) {
    if (active === value) return;
    active = value;
    if (active) load();
    else generation++;
  } };
}
