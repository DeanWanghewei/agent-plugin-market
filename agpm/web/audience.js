"use strict";

// Publication and sharing use the same controls. Only the source checkbox
// changes the base team scope. New invitations never grant immediate access.
function audienceEditor(root, team, path, state, onChange, draft) {
  const {grants,links,users = []} = state?.sharingState || {grants:[],links:[]};
  const initial = state?.scope || "team";
  const canAdd = !state || (state.sharing && !state.hidden && state.versions.some(v => v.status==="published"));
  const picked = new Map(draft?.targets), added = new Set(draft?.users);
  let offset = 0, serial = 0;
  const get = id => root.querySelector("#"+id);
  const names = list => list.map(t => teamLabel(t)).join("、");
  const existing = grants.map(g => ({...g,id:g.consumer_tenant,grantId:g.id}));
  root.innerHTML = `<div class="row spread">
      <h3>谁可以使用</h3>
      <select id="audience" aria-label="使用范围">
        <option value="custom">指定团队或个人</option>
        <option value="platform" ${state?.hidden && initial!=="platform"?"disabled":""}>平台公开</option>
      </select>
    </div>
    <div id="customAccess">
      <label class="audience-row"><input type="checkbox" id="includeSource" ${initial==="team"?"checked":""}
        ${state?.hidden && initial==="restricted"?"disabled":""}>
        <span>${escape(teamLabel(team))} · 归属团队全员</span></label>
      <div class="row" ${canAdd?"":"hidden"}>
        <button type="button" id="findTargets">${icon("people")}指定其他团队</button>
        <button type="button" id="findAccount">${icon("user")}指定个人</button>
      </div>
      <section id="targetPicker" hidden>
        <label class="field">选择接收团队<input type="search" id="findTeam" placeholder="按名称或标识搜索"></label>
        <div id="candidates"></div>
        <div class="row" id="targetPages"><button type="button" id="prevTargets">上一页</button>
          <button type="button" id="nextTargets">下一页</button></div>
        <p class="share-note">无需加入接收团队。每次最多邀请 50 个团队。找不到时，请对方管理员在「系统设置 → 基本设置」开启「接收共享邀请」。</p>
      </section>
      <div id="accountPicker" hidden>
        <label class="field">平台账号<input id="inviteAccount" maxlength="100" autocomplete="off" placeholder="已登录过市场的账号"></label>
        <button type="button" id="addAccount">添加账号</button>
        <small>可使用和下载，不授予维护权限。</small>
      </div>
      <div id="selection"></div>
      <div id="refAccess"></div>
    </div>
    <div id="existingAccess">
      ${existing.map(t=>`<label class="audience-row"><input type="checkbox" checked data-grant="${t.grantId}">
        <span>${escape(teamLabel(t))} · ${t.status==="active"?"已接受":"待接受 · "+expiry(t.expires_at)+" 到期"}</span></label>`).join("")}
      ${users.map(u=>`<label class="audience-row"><input type="checkbox" checked data-user="${escape(u)}">
        <span>${escape(u)} · 个人授权</span></label>`).join("")}
      ${links.map(l=>`<label class="audience-row"><input type="checkbox" checked data-link="${l.id}">
        <span>保留链接 #${l.id} · ${l.claims} 人领取 · ${expiry(l.expires_at)} 到期</span></label>`).join("")}
      ${grants.length+links.length+users.length?'<button type="button" class="link" id="uncheckAll">取消勾选所有已有分享</button>':""}
    </div>
    <div id="accessPreview" aria-live="polite"></div>`;
  const mode = get("audience"), include = get("includeSource");
  mode.value = initial==="platform" ? "platform" : "custom";
  const checked = (attr, yes) => Array.from(root.querySelectorAll(`[data-${attr}]`))
    .filter(x => x.checked===yes).map(x=>x.dataset[attr]);
  function changes() {
    const all = mode.value==="platform";
    return {
      scope:all ? "platform" : include.checked ? "team" : "restricted",
      target_ids:all ? [] : [...picked.keys()], user_ids:all ? [] : [...added],
      grant_ids:checked("grant",false).map(Number), link_ids:checked("link",false).map(Number),
      revoke_users:checked("user",false), reference_names:all ? [] : checked("ref",true),
    };
  }
  function preview() {
    const data = changes(), all = data.scope==="platform";
    const removed = existing.filter(g=>data.grant_ids.includes(g.grantId));
    const retained = existing.filter(g=>!removed.includes(g));
    const active = retained.filter(g=>g.status==="active"), pending = retained.filter(g=>g.status!=="active");
    const keepLinks = links.length - data.link_ids.length;
    const now = ["所有者和协作者", include.checked && team.label+"全员", names(active),
      ...checked("user",true),...data.user_ids,keepLinks && keepLinks+" 条链接的有效领取人"].filter(Boolean);
    const lost = [initial==="platform"&&!all && "平台公开",initial==="team" && data.scope==="restricted" && team.label+"全员权限",
      names(removed),...data.revoke_users,...data.link_ids.map(id=>"链接 #"+id+" 及其领取权限")].filter(Boolean);
    const invitees = [...pending,...(all?[]:picked.values())];
    const lines = [
      [state?"保存后可用":"发布后可用", all?"所有登录账号（含外部账号）可下载完整归档":now.join("、")],
      ["待管理员接受", !all && invitees.length && names(invitees)+" · 新邀请 7 天有效"],
      ["同时邀请引用资源",data.reference_names.join("、")],
      ["将收回或取消",lost.length && lost.join("、")+"。其他渠道的使用权保留。"],
      ["保留已有分享",all && (retained.length||keepLinks||checked("user",true).length) && "以后收窄范围时，这些授权仍可能生效。"],
      ["暂停使用",state && !canAdd && (state.hidden?"资源已隐藏":!state.sharing?"平台已暂停额外分享":"暂无在架版本")],
    ];
    get("customAccess").hidden = all;
    get("accessPreview").innerHTML = lines.filter(([,value])=>value).map(([key,value])=>
      `<div><strong>${key}</strong><span>${escape(value)}</span></div>`).join("");
    const dirty = data.scope!==initial || Object.values(data).some(v=>Array.isArray(v)&&v.length) ||
      picked.size>0 || added.size>0 || Boolean(get("inviteAccount").value.trim());
    onChange(data,Boolean(dirty));
  }
  function selection(teamsChanged=false) {
    const selectedRefs = checked("ref",true);
    get("selection").innerHTML = [...picked.values()].map(t=>`<button type="button" data-drop="${escape(t.id)}">
      ${escape(teamLabel(t))}${t.uncovered?" · "+t.uncovered+" 个引用未覆盖":""} ×</button>`).join("") +
      [...added].map(u=>`<button type="button" data-remove-person="${escape(u)}">${escape(u)} ×</button>`).join("");
    for (const button of get("selection").children) button.onclick=()=>{
      if (button.dataset.drop) {
        picked.delete(button.dataset.drop);
        for (const input of get("candidates").querySelectorAll("input")) input.checked=picked.has(input.value);
      } else added.delete(button.dataset.removePerson);
      selection(Boolean(button.dataset.drop));
    };
    const targets = [...picked.values()];
    const gaps = targets.filter(t=>t.uncovered_refs?.length);
    const refs = [...new Set(targets.flatMap(t=>t.invitable_names || []))];
    const recheck = teamsChanged && selectedRefs.length;
    get("refAccess").innerHTML = (recheck ? '<p role="status">接收团队已变化，请重新勾选要一并邀请的引用资源。</p>' : "") + gaps.map(t=>
      `<p>${escape(t.label)} 尚未覆盖　${escape(t.uncovered_refs.join("、"))}</p>`).join("")+
      (refs.length ? `<strong>一并邀请所选团队使用以下引用资源</strong><p>每项授权覆盖全部在架和后续版本。其他引用请联系其所有者。</p>
        ${refs.map(n=>`<label class="audience-row"><input type="checkbox" data-ref="${escape(n)}">${escape(n)}</label>`).join("")}`:"");
    if (!teamsChanged) for (const input of get("refAccess").querySelectorAll("[data-ref]"))
      input.checked = selectedRefs.includes(input.dataset.ref);
    preview();
  }
  async function search() {
    const run = ++serial;
    const box = get("candidates");
    box.textContent = "正在查询…";
    const current = () => run===serial && box.isConnected && $("sheet").open;
    let rows;
    try {
      rows = await api(path+"/share-targets?"+new URLSearchParams({q:get("findTeam").value.trim(),offset,limit:10}));
    } catch (error) {
      if (!current()) return;
      box.textContent="未能加载，请重新搜索";
      throw error;
    }
    if (!current()) return;
    box.innerHTML = rows.map(t=>{
      const used = existing.some(g=>g.id===t.id);
      return `<label class="audience-row"><input type="checkbox" value="${escape(t.id)}" ${used?"disabled":""}
        ${picked.has(t.id)?"checked":""}><span>${escape(teamLabel(t))}${used?" · 已邀请":""}</span></label>`;
    }).join("") || "没有匹配的可接收团队";
    box.querySelectorAll("input").forEach((input,i)=>input.onchange=task(()=>{
      if (input.checked && picked.size>=50) {
        input.checked=false;
        throw new Error("每次最多邀请 50 个团队");
      }
      if (input.checked) picked.set(rows[i].id,rows[i]); else picked.delete(rows[i].id);
      selection(true);
    }));
    get("targetPages").hidden=!offset && rows.length<10;
    get("prevTargets").disabled=!offset;
    get("nextTargets").disabled=rows.length<10;
  }
  get("prevTargets").onclick=task(()=>{offset=Math.max(0,offset-10); return search();});
  get("nextTargets").onclick=task(()=>{offset+=10; return search();});
  get("findTeam").oninput=task(()=>{offset=0; return search();});
  get("findTargets").onclick=task(()=>{
    const picker = get("targetPicker");
    picker.hidden=!picker.hidden;
    if (!picker.hidden) {get("findTeam").focus(); return search();}
  });
  const account = get("inviteAccount");
  get("findAccount").onclick=()=>{get("accountPicker").hidden=false; account.focus();};
  account.oninput=preview;
  get("addAccount").onclick=task(()=>{
    const username = account.value.trim();
    if (!username || username===user.username || users.includes(username)) throw new Error("请填写其他尚未授权的平台账号");
    added.add(username);
    account.value="";
    selection();
  });
  root.onkeydown=e=>{
    if (e.key==="Enter" && (e.target===account || e.target===get("findTeam"))) {
      e.preventDefault();
      if (e.target===account) get("addAccount").click();
    }
  };
  root.onchange=preview;
  if (get("uncheckAll")) get("uncheckAll").onclick=()=>{
    for (const check of get("existingAccess").querySelectorAll("input")) check.checked=false;
    preview();
  };
  if (draft) {
    mode.value=draft.mode;
    include.checked=draft.includeSource;
    account.value=draft.account;
    get("accountPicker").hidden=!account.value;
  }
  selection();
  return {
    changes,
    snapshot:()=>({mode:mode.value,includeSource:include.checked,targets:[...picked],users:[...added],account:account.value}),
    read() {
      if (mode.value==="platform" && (added.size || picked.size || account.value.trim()))
        throw new Error("请切回指定范围，移除尚未发送的邀请后再公开。");
      if (account.value.trim()) {account.focus(); throw new Error("请先添加账号或清空输入框。");}
      return changes();
    },
    summary:()=>get("accessPreview").innerText,
  };
}
