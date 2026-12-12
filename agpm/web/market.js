"use strict";

const $ = (id) => document.getElementById(id);
const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[c]);

let user, selectedTenant, page = "market", routeVersion = 0;
let catalogRevision = 0;
const roleNames = {admin: "租户管理员", reviewer: "审核者", publisher: "发布者", member: "成员"};
const tenant = () => selectedTenant?.id;
const tenantAPI = (suffix) => "/t/" + encodeURIComponent(tenant()) + suffix;
const safe = (value) => encodeURIComponent(value);

async function api(path, options) {
  const response = await fetch("/api" + path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Object.assign(new Error(typeof error.detail === "string" ? error.detail : "请求失败"), {status: response.status});
  }
  return response.json();
}

function post(path, body, method = "POST") {
  return api(path, {method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
}

function notify(text = "") {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

function task(fn) {
  return async (event) => {
    event?.preventDefault();
    notify();
    try {
      await fn(event);
    } catch (error) {
      const target = $("sheet").open ? $("dialogError") : null;
      if (target) target.textContent = error.message;
      else notify(error.message);
    }
  };
}

function dialog(title, content) {
  $("drawer").innerHTML = `<div class="row spread"><h2>${title}</h2><button id="close" type="button">关闭</button></div>
    <div class="alert" id="dialogError" role="alert"></div>${content}`;
  $("close").onclick = () => $("sheet").close();
  if (!$("sheet").open) $("sheet").showModal();
}

async function showLogin() {
  $("nav").replaceChildren();
  $("tools").replaceChildren();
  const providers = await api("/auth/providers");
  const passwords = providers.filter((provider) => provider.method === "password");
  const oauth = providers.filter((provider) => provider.method === "oauth");
  $("page").innerHTML = `<section class="panel form"><h1>登录团队插件市场</h1>
    ${passwords.length ? `<form id="login">
    ${passwords.length === 1 ? `<p>${escape(passwords[0].label)}</p><input type="hidden" name="provider" value="${escape(passwords[0].id)}">`
      : `<label class="field">登录方式<select name="provider">${passwords.map((adapter) =>
        `<option value="${escape(adapter.id)}">${escape(adapter.label)}</option>`).join("")}</select></label>`}
    <label class="field">SSO 账号<input name="username" autocomplete="username" required></label>
    <label class="field">SSO 密码<input type="password" name="password" autocomplete="current-password" required></label>
    <button class="primary">登录</button></form>` : ""}
    ${oauth.map((provider) => `<p class="stack"><a href="/api/auth/${safe(provider.id)}/start?device=${location.hash === "#device"}">
       使用 ${escape(provider.label)} 登录</a></p>`).join("")}
    ${providers.length ? "" : "<p>管理员尚未配置登录方式。</p>"}</section>`;
  if ($("login")) $("login").onsubmit = task(async (event) => {
    const values = Object.fromEntries(new FormData(event.currentTarget));
    await post("/login", values);
    await start();
  });
}

async function start() {
  try {
    user = await api("/me");
  } catch (err) {
    if (err.status !== 401) throw err;
    await showLogin();
    return;
  }
  selectedTenant = user.tenants.find((item) => item.id === sessionStorage.getItem("agpmTenant")) || user.tenants[0];
  await show(user.superAdmin && !selectedTenant ? "admin" : "market");
  if (location.hash === "#device") device();
}

async function show(next) {
  const revision = ++routeVersion;
  page = next;
  const role = selectedTenant?.role;
  const routes = [["market", "插件市场"]];
  if (role) routes.push(["releases", role === "member" ? "我的提交" : "版本管理"]);
  if (["admin", "reviewer"].includes(role)) routes.push(["metrics", "数据看板"]);
  if (role === "admin" || user.superAdmin) routes.push(["admin", "租户管理"]);
  $("nav").innerHTML = routes.map(([route, label]) =>
    `<button class="${page === route ? "active" : ""}" data-route="${route}">${label}</button>`).join("");
  for (const button of $("nav").querySelectorAll("button")) {
    button.onclick = task(() => show(button.dataset.route));
  }
  $("tools").innerHTML = `<span class="muted">${escape(user.username)}</span>
    ${selectedTenant ? `<select id="tenant" aria-label="租户">${user.tenants.map((item) =>
      `<option value="${escape(item.id)}" ${tenant() === item.id ? "selected" : ""}>${escape(item.label)}</option>`).join("")}</select>` : ""}
    <button id="device">设备授权</button><button id="logout">退出</button>`;
  if ($("tenant")) $("tenant").onchange = task(async (event) => {
    selectedTenant = user.tenants.find((item) => item.id === event.target.value);
    sessionStorage.setItem("agpmTenant", tenant());
    await show("market");
  });
  $("device").onclick = device;
  $("logout").onclick = task(async () => { await post("/logout", {}); location.hash = ""; await start(); });
  $("page").innerHTML = "<p>正在加载…</p>";
  if (page === "market") return market();
  if (page === "releases") return releases(revision);
  if (page === "metrics") return metrics(revision);
  return admin(revision);
}

function market() {
  if (!selectedTenant) {
    $("page").innerHTML = "<section class='panel'><h1>等待加入团队</h1><p>请让租户管理员按 SSO 用户名添加你。</p></section>";
    return;
  }
  $("page").innerHTML = `<section class="hero"><h1>发现团队插件</h1><p>安装 ${escape(selectedTenant.label)} 分享的 Skill 和 MCP。</p>
    <label class="search"><input id="query" placeholder="搜索名称或用途" aria-label="搜索插件"></label>
    </section><div class="filters"><select id="filter" aria-label="插件类型">
    <option value="">全部类型</option><option value="skill">Skill</option><option value="mcp">MCP</option></select>
    <div class="row"><select id="sort" aria-label="排序">
      <option value="popular">最受欢迎</option><option value="recent">最新提交</option><option value="name">名称</option>
    </select><button id="client">客户端</button>${["admin","publisher"].includes(selectedTenant.role)
      ? '<button id="publish" class="primary">发布插件</button>' : ""}</div></div><div class="grid" id="cards"></div>`;
  $("query").oninput = task(catalog);
  $("filter").onchange = $("sort").onchange = task(catalog);
  $("client").onclick = client;
  if ($("publish")) $("publish").onclick = task(publish);
  return catalog();
}

function catalogPath() {
  return tenantAPI("/plugins") + "?" + new URLSearchParams({
    q:$("query").value, kind:$("filter").value, order:$("sort").value,
  });
}

async function catalog() {
  const rev = ++catalogRevision;
  const path = catalogPath();
  const items = await api(path);
  if (rev !== catalogRevision || !$("cards") || path !== catalogPath()) return;
  if (!items.length) {
    $("cards").innerHTML = '<div class="panel blank"><h2>没有找到插件</h2><p>换一个关键词，或清除类型筛选。</p></div>';
    return;
  }
  $("cards").innerHTML = items.map(({manifest, installs30d, comments}, index) => `<article><div class="cardhead">
    <span class="tag ${manifest.type === "mcp" ? "ok" : "skill"}">${manifest.type === "mcp" ? "MCP" : "Skill"}</span>
    <h3>${escape(manifest.title)}</h3></div><p>${escape(manifest.description)}</p><div class="btm">
    <span>v${escape(manifest.version)} · 近 30 天 ${installs30d} 人安装 · ${comments} 条评论</span><button class="link" data-detail="${index}">查看详情 →</button></div></article>`).join("");
  $("cards").querySelectorAll("article").forEach((card, index) => card.onclick = () => detail(items[index]));
}

function detail(item) {
  const {manifest, source} = item;
  dialog("插件详情", `<h1>${escape(manifest.title)}</h1><p>${escape(manifest.description)}</p>
    <div class="section"><h3>来源与权限</h3><p class="source">${source.kind === "zip" ? "ZIP 上传" :
      escape(source.name) + " · " + escape(source.commit)} · v${escape(manifest.version)}</p>
    <p>${escape(JSON.stringify(manifest.permissions || {}))}</p>
    <small class="source">SHA-256　${escape(item.sha256)}</small>
    ${(manifest.inputs || []).map((input) => `<p>${escape(input.label || input.id)}${input.required ? " · 必填" : ""}
      ${input.type === "secret" ? " · 在本机输入" : ""}<br>${escape(input.help)}</p>`).join("")}</div>
    <div class="section"><h3>安装到 Agent</h3>
    <label class="field">目标 Agent<select id="target"><option value="">运行时选择</option><option value="zcode">ZCode</option><option value="codex">Codex</option></select></label>
    <label class="field">安装范围<select id="scope"><option value="user">个人全局</option><option value="project">当前项目</option></select></label>
    <p id="pathTip"></p><div class="code" id="command"></div><button class="primary" id="copy">复制命令</button></div>
    ${item.owned ? `<div class="section"><h3>提交新版本</h3><p>递增清单版本号后，通过客户端提交 ZIP 等待审核。</p>
    <div class="code">agpm push ${escape(item.tenant)}/${escape(manifest.name)} --manifest plugin.json --bundle plugin.zip</div></div>` : ""}
    <section class="section"><h3>评论</h3><form id="comment-form">
      <label class="field">写评论<textarea name="body" maxlength="2000" required></textarea></label>
      <button type="submit" class="primary">发表评论</button></form>
      <div id="comment-list" aria-live="polite"></div></section>`);
  const renderCommand = () => {
    const target = $("target").value;
    $("command").textContent = `agpm install ${item.tenant}/${manifest.name}@${manifest.version} --tenant ${item.tenant}`
      + (target ? " --agent " + target : "") + " --scope " + $("scope").value;
    $("pathTip").textContent = manifest.type === "skill" && target !== "zcode" ?
      "Codex 写入 .agents/skills，其他兼容 Agent 也可能发现该 Skill。" : "";
  };
  $("target").onchange = $("scope").onchange = renderCommand;
  $("copy").onclick = task(async () => {
    try {
      await navigator.clipboard.writeText($("command").textContent);
      $("copy").textContent = "已复制";
    } catch {
      const range = document.createRange();
      range.selectNodeContents($("command"));
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      $("copy").textContent = "已选中，请手动复制";
    }
  });
  renderCommand();
  attachComments(item);
}

function attachComments(item) {
  const path = "/t/" + safe(item.tenant) + "/plugins/" + safe(item.manifest.name) + "/comments";
  const section = $("comment-list");
  const form = $("comment-form");
  const load = async (cursor) => {
    const batch = await api(path + (cursor ? "?before=" + cursor : ""));
    if (!section.isConnected || !$("sheet").open) return;
    if (!cursor) section.replaceChildren();
    else section.querySelector(".load-comments")?.remove();
    for (const comment of batch.items) {
      const entry = document.createElement("div");
      entry.className = "line";
      entry.innerHTML = `<div class="row spread"><strong>${escape(comment.label)}</strong>
        <small>${escape(new Date(comment.created * 1000).toLocaleString())}</small></div>
        <p class="comment-body">${escape(comment.body)}</p>
        ${comment.canDelete ? '<button class="link">删除评论</button>' : ""}`;
      const remove = entry.querySelector("button");
      if (remove) remove.onclick = task(async () => {
        await api(path + "/" + comment.id, {method:"DELETE"});
        await load();
        if ($("cards")) await catalog();
      });
      section.append(entry);
    }
    if (!batch.items.length && !cursor) section.textContent = "暂无评论";
    if (batch.next) {
      const more = document.createElement("button");
      more.className = "load-comments";
      more.textContent = "加载更早的评论";
      more.onclick = task(() => load(batch.next));
      section.append(more);
    }
  };
  form.onsubmit = task(async (event) => {
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      await post(path, Object.fromEntries(new FormData(event.currentTarget)));
      form.reset();
      await load();
      if ($("cards")) await catalog();
    } finally {
      button.disabled = false;
    }
  });
  task(() => load())();
}

function client() {
  dialog("客户端", `<p>在 macOS 或 Linux 上安装 Node.js 18+ 和 Python 3.11+。从 <a href="https://github.com/DeanWanghewei/agent-plugin-market/releases/tag/v0.1.0" target="_blank" rel="noopener">GitHub Releases</a> 下载客户端包，在下载目录执行命令。</p>
    <div class="code" id="clientCommand"></div>
    <p>登录时在市场打开「设备授权」核对设备码。安装插件前将管理员提供的公钥设置为 AGPM_SIGNING_KEY。</p>`);
  $("clientCommand").textContent = "npm install -g ./agent-plugin-market-0.1.0.tgz\nexport AGPM_ORIGIN=" + location.origin + "\nagpm login\nagpm doctor";
}

function device() {
  dialog("设备授权", `<form id="approve"><label class="field">终端显示的设备码
    <input name="code" autocomplete="off" required minlength="8" maxlength="8"></label>
    <button class="primary">检查设备</button></form><div id="deviceInfo"></div>`);
  $("approve").onsubmit = task(async (event) => {
    const code = new FormData(event.currentTarget).get("code");
    const entry = await post("/device/approve", {code, action:"inspect"});
    $("deviceInfo").innerHTML = `<div class="hint">设备 ${escape(entry.name)} · 允许读取和安装本人有权限的插件${entry.publish ? "，以及提交本人插件的新版本" : ""}</div>
      <button id="accept" class="primary">确认授权</button>`;
    $("accept").onclick = task(async () => {
      await post("/device/approve", {code, action:"approve"});
      $("deviceInfo").textContent = "已授权，请返回终端";
    });
  });
}

async function publish() {
  const sources = await api(tenantAPI("/sources"));
  dialog("提交插件版本", `<form id="upload" class="section">
    <label class="field">来源<select name="source"><option value="">上传 ZIP</option>
      ${sources.map((source) => `<option>${escape(source)}</option>`).join("")}</select></label>
    <label class="field" id="archiveField">ZIP 制品<input name="bundle" type="file" accept=".zip,application/zip" required></label>
    <label class="field">插件清单<textarea name="manifest" required spellcheck="false"></textarea></label>
    <button class="primary">校验并送审</button>
    </form>`);
  const form = $("upload");
  form.elements.manifest.value = JSON.stringify({
    schemaVersion: 1, name: "", version: "1.0.0", type: "skill", title: "", description: "",
  }, null, 2);
  form.elements.source.onchange = () => {
    const archive = !form.elements.source.value;
    $("archiveField").hidden = !archive;
    form.elements.bundle.required = archive;
    form.elements.bundle.disabled = !archive;
  };
  form.onsubmit = task(async () => {
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      await api(tenantAPI("/releases"), {method:"POST", body:new FormData(form)});
      $("sheet").close();
      await show("releases");
      notify("版本已送审");
    } finally {
      button.disabled = false;
    }
  });
}

async function releases(revision) {
  const items = await api(tenantAPI("/reviews"));
  if (revision !== routeVersion) return;
  const role = selectedTenant.role;
  $("page").innerHTML = `<div class="title"><h1>版本管理</h1>${["admin","publisher"].includes(role)
    ? '<button id="publish" class="primary">发布插件</button>' : ""}</div>
    <section class="panel">${items.map(({descriptor, status, submitter, review_note}, index) => `
      <div class="line row spread"><span><strong>${escape(descriptor.manifest.title)}</strong>
      · v${escape(descriptor.manifest.version)} · ${escape(submitter)}
      ${review_note ? "<br>" + escape(review_note) : ""}</span>
      <span class="tag">${({pending:"待审核", published:"已发布", rejected:"已驳回", withdrawn:"已下架", revoked:"已撤销"})[status]}</span>
      <button data-review="${index}">查看</button></div>`).join("") || "<p>暂无版本</p>"}</section>`;
  if ($("publish")) $("publish").onclick = task(publish);
  for (const button of $("page").querySelectorAll("[data-review]")) {
    button.onclick = () => review(items[button.dataset.review]);
  }
}

function review(item) {
  const data = item.descriptor, meta = data.manifest;
  const path = "/releases/" + safe(meta.name) + "/" + safe(meta.version);
  const canReview = item.submitter !== user.username && ["admin","reviewer"].includes(selectedTenant.role) && item.status === "pending";
  const canRemove = selectedTenant.role === "admin" && item.status === "published";
  const actions = canReview ? {publish:"批准发布", reject:"驳回"} : canRemove ? {withdraw:"下架", revoke:"撤销"} : {};
  dialog("审查版本", `<h3>${escape(meta.title)} · v${escape(meta.version)}</h3>
    <p>${escape(meta.description)}</p><p class="source">制品摘要 ${escape(data.sha256)}</p>
    <p>清单声明 ${escape(JSON.stringify(meta.permissions || {}))}</p>
    <a href="/api${tenantAPI(path + "/review-artifact")}">下载待审归档</a>
    <details class="section"><summary>查看制品文件清单（${data.files.length}）</summary>
    <ul>${data.files.map((name) => "<li>" + escape(name) + "</li>").join("")}</ul></details>
    ${Object.keys(actions).length ? `<form id="review"><label class="field">审核理由<input name="note" required maxlength="500"></label>
      <div class="row">${Object.entries(actions).map(([key,label]) => `<button name="decision" value="${key}">${label}</button>`).join("")}</div></form>` : ""}`);
  if ($("review")) $("review").onsubmit = task(async (event) => {
    const note = new FormData(event.currentTarget).get("note");
    await post(tenantAPI(path + "/review"), {note, decision:event.submitter.value, sha256:data.sha256});
    $("sheet").close();
    await show("releases");
  });
}

async function metrics(revision) {
  $("page").innerHTML = '<div class="title"><h1>数据看板</h1><select id="days"><option>30</option><option>7</option></select></div><div id="metrics"></div>';
  $("days").setAttribute("aria-label", "统计范围（天）");
  const load = task(async () => {
    const days = $("days").value;
    const result = await api(tenantAPI("/metrics?days=" + days));
    if (revision !== routeVersion || $("days").value !== days) return;
    const counts = Object.fromEntries(result.counts.map((item) => [item.stage, item.total]));
    const installed = counts.installed || 0, failed = counts.failed || 0;
    const verified = counts.verified || 0, verifyFailed = counts.verify_failed || 0;
    const percent = (yes, total) => total ? (100 * yes / total).toFixed(1) + "%" : "—";
    const panel = (title, rows, key) => `<div class="panel"><h3>${title}</h3>${rows.map((item) =>
      `<div class="row line spread"><span>${escape(item[key])}</span><strong>${item.total}</strong></div>`).join("") || "<p>暂无数据</p>"}</div>`;
    $("metrics").innerHTML = `<p>最近 ${days} 天</p><div class="stats stack">
      ${[["安装人数", result.users], ["成功写入", installed], ["写入成功率", percent(installed, installed + failed)],
        ["验证通过率", percent(verified, verified + verifyFailed)]].map(([label,n]) =>
          `<div class="panel"><p>${label}</p><div class="num">${n}</div></div>`).join("")}</div>
      <div class="split">${panel("热门插件", result.popular,"name")}${panel("Agent 分布", result.agents,"agent")}</div>
      <div class="split">${panel("每日首次写入", result.trend, "day")}
      ${panel("失败原因",result.failures.map((row) => ({...row,reason:({
        configuration:"配置冲突或写入失败",verification:"验证失败",download:"下载失败",runtime:"运行环境",
      })[row.reason] || "其他"})),"reason")}</div>`;
  });
  $("days").onchange = load;
  await load();
}

async function admin(revision) {
  const canManage = selectedTenant?.role === "admin";
  const [platform, members] = await Promise.all([
    user.superAdmin ? api("/admin/tenants") : [],
    canManage ? api(tenantAPI("/members")) : [],
  ]);
  if (revision !== routeVersion) return;
  $("page").innerHTML = `<div class="title"><h1>租户管理</h1></div><div class="split">
    ${canManage ? `<section class="panel"><h2>${escape(selectedTenant.label)} · 成员</h2>
      ${members.map((item) => `<div class="line row spread"><span>${escape(item.user)}</span><span class="tag">${roleNames[item.role]}</span></div>`).join("")}
      <form id="member"><label class="field">SSO 用户名<input name="username" required></label>
      <label class="field">角色<select name="role">${Object.entries(roleNames).map(([key,label]) =>
          `<option value="${key}">${label}</option>`).join("")}<option value="remove">移除成员</option></select></label>
      <button class="primary">保存角色</button></form></section>` : ""}
    ${user.superAdmin ? `<section class="panel"><h2>平台租户</h2>
      ${platform.map((item) => `<div class="line">${escape(item.label)} · ${escape(item.id)}</div>`).join("")}
      <form id="create"><label class="field">租户标识<input name="id" required pattern="[a-z0-9]+(-[a-z0-9]+)*"></label>
      <label class="field">名称<input name="label" required></label>
      <label class="field">首位管理员 SSO 用户名<input name="admin" required></label>
      <button class="primary">创建租户</button></form></section>` : ""}</div>`;
  if ($("create")) $("create").onsubmit = task(async (event) => {
    await post("/admin/tenants", Object.fromEntries(new FormData(event.currentTarget)));
    user = await api("/me");
    selectedTenant ||= user.tenants[0];
    await show("admin");
  });
  if ($("member")) $("member").onsubmit = task(async (event) => {
    await post(tenantAPI("/members"), Object.fromEntries(new FormData(event.currentTarget)), "PUT");
    await show("admin");
  });
}

task(start)();
