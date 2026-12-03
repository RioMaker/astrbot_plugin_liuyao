const ENDPOINT = "manage/reading-chats";
const ATTACHMENT_LIMIT = 4;

export function mountReadingChat(bridge, { node, button, time, operationId }) {
  const $ = (id) => document.getElementById(id);
  const get = (key) => $(`reading-chat-${key}`);
  const picker = (key) => $(`chat-picker-${key}`);
  const say = (element, message = "", error = false) => {
    element.textContent = message;
    element.classList.toggle("error", error);
    element.hidden = !message;
  };
  const label = (identity) => identity.source === "astrbot_config"
    ? `AstrBot 管理员 · ${identity.id}` : `后台登录账号 · ${identity.id}`;

  let active = false, chatId = "", detail = null, turns = [], hasOlder = false;
  let page = 1, pages = 1, listVersion = 0, threadVersion = 0, timer;
  let casePage = 1, casePages = 1, caseResults = [], caseVersion = 0, pickerMode = "";
  let draft = [], mutation = false, retryRequest;

  function updateControls() {
    const waiting = turns.at(-1)?.status === "pending";
    const readOnly = Boolean(detail?.archived_at);
    get("archive").hidden = readOnly;
    get("archive").disabled = waiting || mutation;
    get("compose").hidden = readOnly;
    get("send").disabled = waiting || mutation || !(get("message").value.trim() || draft.length);
    get("send").textContent = waiting ? "等待 AI 回复" : "发送";
    get("message").disabled = mutation;
    get("new").disabled = mutation;
    get("add-case").disabled = get("add-new").disabled = mutation || draft.length >= ATTACHMENT_LIMIT;
    for (const control of get("attachments").querySelectorAll("button")) control.disabled = mutation;
    for (const control of get("messages").querySelectorAll(".chat-retry")) control.disabled = waiting || mutation;
    $("chat-archive-confirm").disabled = mutation || waiting;
  }

  async function loadList() {
    const ticket = ++listVersion;
    try {
      const data = await bridge.apiGet(ENDPOINT, { page, state: get("state").value });
      if (!active || ticket !== listVersion) return;
      page = data.page;
      pages = data.pages;
      get("page").textContent = `${page} / ${pages}`;
      get("prev").disabled = page <= 1;
      get("next").disabled = page >= pages;
      get("default").textContent = `新对话身份 · ${label(data.identity)}`;
      const rows = data.items.map((chat) => {
        const control = button(chat.title, () => openChat(chat.id), "secondary chat-list-item");
        control.dataset.chat = chat.id;
        control.setAttribute("aria-pressed", String(chat.id === chatId));
        control.append(node("small", `${chat.archived_at ? "已归档 · " : ""}${time(chat.updated_at)}`));
        return control;
      });
      get("list").replaceChildren(...rows);
      say(get("list-status"), rows.length ? "" : "当前没有对话。");
    } catch (error) {
      if (active && ticket === listVersion) say(get("list-status"), error.message || "读取对话列表失败。", true);
    }
  }

  function caseCard(record, key, expanded) {
    const item = node("details", "", "chat-case");
    item.dataset.card = key;
    item.open = expanded.has(key);
    const { cast } = record, chart = cast.chart;
    const source = record.source === "library" ? `引用 #${record.serial}` : "新起卦";
    const hexagrams = cast.moving_lines.length ? `${cast.primary_name} → ${cast.changed_name}` : `${cast.primary_name} · 静卦`;
    item.append(node("summary", `${source} · ${hexagrams}`));
    if (record.question) item.append(node("p", record.question, "chat-bubble-text"));
    const calendar = chart.calendar;
    item.append(node("p", `${time(record.created_at)} · ${record.intent_label} · 初爻至上爻 ${cast.lines.join(" ")}`, "help"));
    if (calendar?.status === "已计算") {
      item.append(node("p", `月建 ${calendar.month_branch} · 日辰 ${calendar.day_branch} · 旬空 ${calendar.xun_kong}`, "help"));
    }
    const lines = node("ol", "", "chat-lines");
    for (const line of chart.primary || []) {
      const moved = cast.moving_lines.includes(line.position);
      const changed = moved ? chart.changed?.[line.position - 1]?.label : "";
      const text = [line.spirit, line.role, line.label, changed ? `→ ${changed}` : moved ? "动" : "",
        line.hidden?.label ? `伏神 ${line.hidden.label}` : ""].filter(Boolean);
      lines.append(node("li", text.join(" · ")));
    }
    if (lines.children.length) item.append(lines);
    if (record.verdict) item.append(node("p", `所引卦例原断 · ${record.verdict}`, "help"));
    return item;
  }

  function renderThread({ older = false, scroll = false } = {}) {
    const log = get("log"), previousHeight = log.scrollHeight, previousTop = log.scrollTop;
    const atBottom = previousHeight - previousTop - log.clientHeight < 60;
    const expanded = new Set([...get("messages").querySelectorAll("details[open]")].map((item) => item.dataset.card));
    get("title").textContent = detail.title;
    get("identity").textContent = label({ id: detail.administrator_id, source: detail.identity_source });
    get("archived").textContent = detail.archived_at ? `已归档 · ${time(detail.archived_at)} · 只读` : "";
    get("archived").hidden = !detail.archived_at;
    get("older").hidden = !hasOlder;
    const fragment = document.createDocumentFragment();
    for (const turn of turns) {
      const user = node("div", "", "chat-bubble chat-user");
      user.append(node("small", `管理员 · ${time(turn.at)}`, "chat-bubble-meta"), node("p", turn.message, "chat-bubble-text"));
      for (const record of turn.attachments) user.append(caseCard(record, `${turn.id}:${record.case_id}`, expanded));
      const assistant = node("div", "", "chat-bubble chat-assistant");
      const meta = ["AI", turn.completed_at ? time(turn.completed_at) : "", turn.model || turn.provider].filter(Boolean);
      assistant.append(node("small", meta.join(" · "), "chat-bubble-meta"));
      const pending = turn.status === "pending";
      assistant.append(node("p", pending ? "正在预审并解卦…" : turn.reply, `chat-bubble-text${pending ? " chat-waiting" : ""}`));
      if (!detail.archived_at && ["failed", "interrupted"].includes(turn.status)) {
        assistant.append(button("重试本轮", () => send({ retry_turn_id: turn.id }), "secondary chat-retry"));
      }
      fragment.append(user, assistant);
    }
    get("messages").replaceChildren(fragment);
    get("empty").hidden = true;
    get("thread").hidden = false;
    updateControls();
    if (older) log.scrollTop = previousTop + log.scrollHeight - previousHeight;
    else if (scroll || atBottom) log.scrollTop = log.scrollHeight;
  }

  async function loadThread({ older = false, scroll = false } = {}) {
    clearTimeout(timer);
    const id = chatId, ticket = ++threadVersion;
    if (!id || !active) return;
    try {
      const data = await bridge.apiGet(`${ENDPOINT}/${encodeURIComponent(id)}`, older ? { before: turns[0].id } : {});
      if (!active || ticket !== threadVersion) return;
      const wasPending = turns.at(-1)?.status === "pending";
      const changed = !detail || detail.updated_at !== data.chat.updated_at || older || scroll
        || data.turns.some((turn) => turns.find((row) => row.id === turn.id)?.status !== turn.status);
      detail = data.chat;
      if (older || !turns.length || turns[0].id === data.turns[0]?.id) hasOlder = data.has_older;
      const merged = new Map(turns.map((turn) => [turn.id, turn]));
      for (const turn of data.turns) merged.set(turn.id, turn);
      turns = Array.from(merged.values()).sort((a, b) => a.id - b.id);
      if (changed) renderThread({ older, scroll });
      say(get("status"));
      if (turns.at(-1)?.status === "pending") timer = setTimeout(loadThread, 1200);
      else if (wasPending) loadList();
    } catch (error) {
      if (active && ticket === threadVersion) {
        say(get("status"), error.message || "读取对话失败，刷新后重试。", true);
        if (!detail) get("empty").textContent = "刷新或从列表重新打开对话。";
      }
    }
  }

  function openChat(id) {
    if (mutation) return;
    if (id !== chatId) {
      chatId = id;
      turns = [];
      detail = null;
      draft = [];
      get("message").value = "";
      renderDraft();
      get("thread").hidden = true;
      get("empty").hidden = false;
      get("empty").textContent = "正在读取对话…";
    }
    for (const row of get("list").children) row.setAttribute("aria-pressed", String(row.dataset.chat === id));
    return loadThread({ scroll: true });
  }

  function renderDraft() {
    const chips = draft.map(({ label }, index) => {
      const chip = node("span", "", "chat-chip");
      const remove = button("×", () => { draft.splice(index, 1); renderDraft(); }, "secondary");
      remove.setAttribute("aria-label", `移除 ${label}`);
      chip.append(node("span", label), remove);
      return chip;
    });
    get("attachments").replaceChildren(...chips);
    updateControls();
  }

  async function post(endpoint, payload) {
    const signature = JSON.stringify([endpoint, payload]);
    if (retryRequest?.signature !== signature) retryRequest = { signature, id: operationId() };
    const response = await bridge.apiPost(endpoint, { ...payload, request_id: retryRequest.id });
    retryRequest = null;
    return response;
  }

  async function send(payload) {
    if (mutation || detail?.archived_at || turns.at(-1)?.status === "pending") return;
    mutation = true;
    updateControls();
    try {
      await post(`${ENDPOINT}/${encodeURIComponent(chatId)}/turns`, payload);
      if (!("retry_turn_id" in payload)) {
        get("message").value = "";
        draft = [];
        renderDraft();
      }
      await loadThread({ scroll: true });
      loadList();
    } catch (error) {
      say(get("status"), error.message || "发送失败，请重试。", true);
    } finally {
      mutation = false;
      updateControls();
    }
  }

  async function loadCases() {
    const ticket = ++caseVersion;
    picker("case").replaceChildren(node("option", "正在查找卦例…"));
    picker("submit").disabled = true;
    picker("prev").disabled = picker("next").disabled = true;
    say(picker("status"));
    try {
      const data = await bridge.apiGet("optimize/cases", { page: casePage, search: picker("search").value, feedback: "all" });
      if (ticket !== caseVersion || !get("picker").open) return;
      caseResults = data.items;
      casePage = data.page;
      casePages = data.pages;
      picker("page").textContent = `${casePage} / ${casePages}`;
      const empty = node("option", caseResults.length ? "选择一个卦例" : "没有符合条件的卦例");
      empty.value = "";
      picker("case").replaceChildren(empty, ...caseResults.map((row) => {
        const option = node("option", `#${row.serial} · ${row.primary || "历史卦例"} · ${row.question || "未记录问题"}`);
        option.value = row.id;
        return option;
      }));
      picker("prev").disabled = casePage <= 1;
      picker("next").disabled = casePage >= casePages;
    } catch (error) {
      if (ticket === caseVersion) say(picker("status"), error.message || "读取卦例失败。", true);
    }
  }

  function configurePicker() {
    const source = picker("source").value;
    const library = source === "case";
    const showQuestion = source === "new" || pickerMode === "start";
    picker("library").hidden = !library;
    picker("case").required = library;
    picker("question-field").hidden = !showQuestion;
    picker("question").required = source === "new";
    picker("question-label").textContent = library ? "补充问题（可选）" : "这次所问";
    picker("question").placeholder = library ? "留空沿用原问" : "这个项目本月能交付吗？";
    picker("submit").disabled = library;
    if (library) loadCases();
    else { caseVersion++; say(picker("status")); }
  }

  function openPicker(mode, source = "new") {
    if (mutation || (mode === "attach" && draft.length >= ATTACHMENT_LIMIT)) return;
    pickerMode = mode;
    casePage = 1;
    get("plus").open = false;
    picker("title").textContent = mode === "start" ? "新建解卦对话" : source === "new" ? "新起一卦" : "引用卦例";
    picker("source-field").hidden = mode !== "start";
    picker("source").value = source;
    picker("question").value = "";
    picker("search").value = "";
    picker("submit").textContent = mode === "start" ? "开始解卦" : "添加到消息";
    get("picker").showModal();
    configurePicker();
  }

  async function submitPicker(event) {
    event.preventDefault();
    if (mutation) return;
    const source = picker("source").value;
    const question = picker("question").value.trim();
    const selected = caseResults.find((row) => row.id === picker("case").value);
    if (source === "case" && !selected) return;
    if (source === "new" && !question) { say(picker("status"), "请填写这次要问的事情。", true); return; }
    if (pickerMode === "attach") {
      if (source === "case" && draft.some(({ payload }) => payload.case_id === selected.id)) {
        say(picker("status"), "本轮已经添加这个卦例。", true);
        return;
      }
      draft.push(source === "case"
        ? { label: `#${selected.serial} ${selected.primary || "卦例"}`, payload: { source, case_id: selected.id } }
        : { label: `新卦 · ${question}`, payload: { source, question } });
      renderDraft();
      get("picker").close();
      get("message").focus();
      return;
    }
    mutation = true;
    picker("submit").disabled = picker("close").disabled = true;
    updateControls();
    let result;
    try {
      result = await post(`${ENDPOINT}/start`, source === "case" ? { source, question, case_id: selected.id } : { source, question });
    } catch (error) {
      say(picker("status"), error.message || "创建对话失败，请重试。", true);
    } finally {
      mutation = false;
      picker("submit").disabled = picker("close").disabled = false;
      updateControls();
    }
    if (result) {
      get("picker").close();
      get("state").value = "active";
      page = 1;
      openChat(result.id);
      loadList();
    }
  }

  async function archive() {
    if (mutation) return;
    mutation = true;
    updateControls();
    try {
      await bridge.apiPost(`${ENDPOINT}/${encodeURIComponent(chatId)}/archive`, {});
      get("state").value = "archived";
      page = 1;
      await loadThread();
      loadList();
    } catch (error) {
      say(get("status"), error.message || "归档失败。", true);
    } finally {
      $("reading-chat-archive-dialog").close();
      mutation = false;
      updateControls();
    }
  }

  get("state").addEventListener("change", () => { page = 1; loadList(); });
  get("refresh").addEventListener("click", () => { loadList(); loadThread(); });
  get("prev").addEventListener("click", () => { if (page > 1) { page--; loadList(); } });
  get("next").addEventListener("click", () => { if (page < pages) { page++; loadList(); } });
  get("older").addEventListener("click", () => loadThread({ older: true }));
  get("message").addEventListener("input", updateControls);
  get("message").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !get("send").disabled) get("compose").requestSubmit();
  });
  get("compose").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!get("send").disabled) send({ message: get("message").value, attachments: draft.map((item) => item.payload) });
  });
  get("new").addEventListener("click", () => openPicker("start"));
  get("add-case").addEventListener("click", () => openPicker("attach", "case"));
  get("add-new").addEventListener("click", () => openPicker("attach"));
  get("archive").addEventListener("click", () => $("reading-chat-archive-dialog").showModal());
  $("chat-archive-close").addEventListener("click", () => $("reading-chat-archive-dialog").close());
  $("chat-archive-confirm").addEventListener("click", archive);
  picker("close").addEventListener("click", () => get("picker").close());
  get("picker").addEventListener("cancel", (event) => { if (mutation) event.preventDefault(); });
  picker("source").addEventListener("change", () => { casePage = 1; configurePicker(); });
  picker("case").addEventListener("change", () => { picker("submit").disabled = !picker("case").value; });
  picker("find").addEventListener("click", () => { casePage = 1; loadCases(); });
  picker("search").addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); picker("find").click(); }
  });
  picker("prev").addEventListener("click", () => { if (casePage > 1) { casePage--; loadCases(); } });
  picker("next").addEventListener("click", () => { if (casePage < casePages) { casePage++; loadCases(); } });
  picker("form").addEventListener("submit", submitPicker);

  return { setActive(value) {
    if (active === value) return;
    active = value;
    if (active) {
      loadList();
      if (chatId) { turns = []; loadThread({ scroll: true }); }
    } else {
      clearTimeout(timer);
      listVersion++;
      threadVersion++;
    }
  } };
}
