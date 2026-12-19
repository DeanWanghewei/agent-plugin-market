"use strict";

// Activity is personal to the signed-in account, across its authorized teams.
const activity = (() => {
  const filters = {
    "":"个人筛选", starred:"我的收藏", recent:"最近使用", subscribed:"更新订阅",
    shared:"分享给我的", claimed:"我领取的",
  };
  const tabs = {pending:"待我处理", related:"与我相关", system:"系统通知"};
  const empty = {
    pending:"暂无需要你处理的事项。",
    related:"最近没有申请、提交或分享动态。",
    system:"暂无订阅更新。可在资源详情订阅新版，打开最新版本后提醒会自动消失。",
  };
  const statuses = {
    approved:"已批准", pending:"待处理", published:"已发布", rejected:"已驳回", cancelled:"已撤回",
    active:"已接受", declined:"已拒绝", expired:"已过期", revoked:"已终止",
  };
  let badgeRequest = 0, pageRequest = 0;

  function setupFilter() {
    const filter = $("personalView");
    for (const [key, label] of Object.entries(filters)) filter.add(new Option(label, key));
    filter.onchange = task(() => {
      const recent = $("sort").querySelector('[data-order="recent"]');
      recent.textContent = filter.value === "recent" ? "最近使用" : "最近更新";
      if (recent.getAttribute("aria-pressed") === "true") $("sort").querySelector("span").textContent = recent.textContent;
      return catalog();
    });
  }

  function badge(pending, updates) {
    const nav = document.querySelector('[data-route="activity"]');
    if (!nav || !Number.isInteger(pending) || !Number.isInteger(updates)) return;
    const count = pending + updates;
    nav.textContent = count ? "消息 " + (count > 99 ? "99+" : count) : "消息";
    nav.title = pending + " 项待办，" + updates + " 条订阅更新";
  }

  async function refreshBadge() {
    const request = ++badgeRequest;
    try {
      const result = await api("/me/activity?summary=true");
      if (request === badgeRequest) badge(result.pending, result.updates);
    } catch {
      // Opening the message center offers an explicit retry without blocking other pages.
    }
  }

  function attach(item) {
    const controls = $("personalActions");
    const path = tenantAPI("/plugins/" + safe(item.manifest.name) + "/activity", item.tenant);
    const account = user.username;
    const revision = routeVersion;
    const active = () => controls.isConnected && $("sheet").open && account === user?.username;
    const save = data => post(path, {account, ...data}, "PUT");
    function render(state) {
      if (!active() || typeof state.starred !== "boolean") return;
      controls.replaceChildren();
      for (const [key, label, undo] of [["starred","收藏","取消收藏"], ["subscribed","订阅更新","取消订阅"]]) {
        const button = document.createElement("button");
        button.className = "link";
        button.textContent = state[key] ? undo : label;
        button.setAttribute("aria-pressed", String(state[key]));
        if (key === "subscribed") button.title = "发布新版时在消息中心提醒我";
        controls.append(button);
        button.onclick = task(async () => {
          if (!active() || controls.inert) return;
          controls.inert = true;
          try {
            const next = await save({[key]:!state[key]});
            if (!active()) return;
            controls.inert = false;
            render(next);
            controls.querySelectorAll("button")[key === "starred" ? 0 : 1].focus({preventScroll:true});
            if ($("personalView")?.value === key) await catalog();
            if (key === "subscribed") refreshBadge();
          } finally {
            controls.inert = false;
          }
        });
      }
    }
    async function load() {
      try {
        const state = await save({viewed:item.manifest.version});
        render(state);
        if (revision !== routeVersion || !state.subscribed) return;
        if (page === "activity") center(revision, $("activityTabs")?.querySelector('[aria-pressed="true"]')?.dataset.messages);
        else refreshBadge();
      } catch {
        if (!active()) return;
        controls.innerHTML = '<button class="link">重新加载收藏与订阅</button>';
        controls.firstChild.onclick = load;
      }
    }
    load();
  }

  function message(row, pending) {
    const resource = row.tenant + "/" + row.name;
    const states = {
      review: [resource + " · v" + row.version, pending ? row.submitter + " 提交了新版本" : "我的版本提交",
        pending ? "审核版本" : "查看提交"],
      invite: [resource + " → " + row.consumer_tenant, pending ? "收到团队共享邀请" : "发出的共享邀请",
        pending ? "处理邀请" : "管理分享"],
      join: [row.tenant, pending ? row.applicant + " 申请入队" : "我的入队申请", pending ? "审批入队" : "申请记录"],
      create: [row.tenant, pending ? row.applicant + " 申请建队" : "我的建队申请", pending ? "审批建队" : "申请记录"],
      personal: [resource, "有人向你分享了资源", "查看资源"],
      update: [resource + " · v" + row.version, "订阅的资源已更新", "查看新版"],
    };
    const [title, summary, action] = states[row.kind];
    const date = row.at ? new Date(row.at * 1000).toLocaleString() : "";
    const expires = row.expires_at && !row.at && (!row.status || row.status === "pending")
      ? new Date(row.expires_at * 1000).toLocaleString() + " 到期" : "";
    const status = row.kind === "review" && row.status === "pending" ? "待所有者确认" : statuses[row.status];
    return `<div class="line row spread"><div><strong>${escape(title)}</strong>
      <p>${escape([summary, status, date || expires].filter(Boolean).join(" · "))}</p></div>
      <button>${action}</button></div>`;
  }

  async function open(row, pending) {
    if (row.kind === "review") return viewReview(row.tenant, row.name, row.version);
    if (row.kind === "personal" || row.kind === "update") return openRelease(row.tenant, row.name);
    if (row.kind === "invite" && !pending) return permissions(row.tenant, row.name);
    if (!pending) return show("settings", "requests");
    if (row.kind !== "create") {
      const target = row.kind === "invite" ? row.consumer_tenant : row.tenant;
      const team = user.tenants.find(t => t.id === target && t.role === "admin");
      if (!team) throw new Error("团队权限已变化，请刷新后重试。");
      selectedTenant = team;
      sessionStorage.setItem("agpmTenant", target);
    }
    const load = show("settings", {invite:"inbox", join:"joins", create:"creates"}[row.kind]);
    const revision = routeVersion;
    await load;
    if (revision !== routeVersion || !$("teamPanel")) return;
    const key = row.kind === "invite" ? "inbox" : "id";
    const target = $("teamPanel").querySelector(`[data-${key}="${Number(row.id)}"]`)?.closest(".line");
    if (target) {
      target.tabIndex = -1;
      target.focus();
      target.scrollIntoView({block:"center"});
    }
  }

  async function center(revision, selected) {
    const request = ++pageRequest;
    badgeRequest++;
    const current = () => request === pageRequest && revision === routeVersion;
    let data;
    try {
      data = await api("/me/activity");
      if (!Object.keys(tabs).every(key => Array.isArray(data[key]))) throw new Error("消息服务不可用");
    } catch (err) {
      if (!current()) return;
      $("page").innerHTML = `<section class="panel"><p>${escape(err.message)}</p><button id="reloadMessages">重新加载消息</button></section>`;
      $("reloadMessages").onclick = () => center(revision, selected);
      return;
    }
    if (!current()) return;
    badge(data.pending.length, data.system.length);
    $("page").innerHTML = `<div class="title"><h1>消息中心</h1><button id="reloadMessages">刷新</button></div>
      <div id="activityTabs" class="resource-nav" role="group" aria-label="消息分类">
        ${Object.entries(tabs).map(([key, label]) => `<button data-messages="${key}">${label} ${data[key].length}</button>`).join("")}
      </div><section id="activityList" class="panel" aria-live="polite"></section>`;
    function choose(key) {
      selected = key;
      const rows = data[key];
      for (const tab of $("activityTabs").children) tab.setAttribute("aria-pressed", tab.dataset.messages === key);
      $("activityList").innerHTML = rows.map(row => message(row, key === "pending")).join("") || `<p>${empty[key]}</p>`;
      $("activityList").querySelectorAll("button").forEach((button, i) => {
        button.onclick = task(() => open(rows[i], key === "pending"));
      });
    }
    for (const tab of $("activityTabs").children) tab.onclick = () => choose(tab.dataset.messages);
    $("reloadMessages").onclick = () => center(revision, selected);
    choose(selected || (data.pending.length ? "pending" : data.system.length ? "system" : "related"));
  }

  return {attach, center, refreshBadge, setupFilter};
})();
