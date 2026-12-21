"use strict";

// Keep form values on the original controls. A top-layer list escapes scrolling
// dialogs and account menus without letting the OS place it over the field.
if ("showPopover" in HTMLElement.prototype) {
  const selector = 'select:not([multiple]):enabled, input[data-suggestions]:enabled';
  const list = document.createElement("div");
  list.id = "dropdown";
  list.popover = "manual";
  list.setAttribute("role", "listbox");
  let field, options, active, frame, typed, typedAt, lastBox;
  // Reference choices can arrive in batches while the list is already open.
  const changes = new MutationObserver(() => openList(field));

  // Coalesce movement, including scrolling inside dialogs. No polling while idle.
  function schedulePosition() {
    if (field && frame == null) frame = requestAnimationFrame(positionList);
  }
  const sizes = new ResizeObserver(schedulePosition);
  const layout = new MutationObserver(records => {
    if (records.some(record => !list.contains(record.target))) schedulePosition();
  });

  function closeList() {
    if (!field) return;
    changes.disconnect();
    sizes.disconnect();
    layout.disconnect();
    cancelAnimationFrame(frame);
    frame = null;
    list.remove();
    list.replaceChildren();
    options = null;
    lastBox = null;
    field.removeAttribute("aria-controls");
    field.removeAttribute("aria-activedescendant");
    field.setAttribute("aria-expanded", "false");
    field = null;
  }

  function positionList() {
    frame = null;
    if (!field.isConnected || !list.isConnected) return closeList();
    const box = field.getBoundingClientRect();
    const viewport = window.visualViewport;
    const top = box.bottom + 6;
    const available = viewport.offsetTop + viewport.height - top - 6;
    if (!box.width || available < 24 || box.bottom <= viewport.offsetTop || field.matches(":disabled")) {
      closeList();
      return;
    }
    if (!lastBox || lastBox.left !== box.left || lastBox.top !== top ||
        lastBox.width !== box.width || lastBox.available !== available) {
      lastBox = {left:box.left, top, width:box.width, available};
      list.style.left = box.left + "px";
      list.style.top = top + "px";
      list.style.width = box.width + "px";
      list.style.maxHeight = Math.min(300, available) + "px";
      // The field can slide behind a sticky header inside a scrolling dialog.
      const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
      if (!field.contains(hit)) {
        closeList();
        return;
      }
    }
  }

  function highlight(index) {
    list.children[active]?.classList.remove("active");
    active = index;
    const row = list.children[index];
    if (!row) return;
    field.setAttribute("aria-activedescendant", row.id);
    row.classList.add("active");
    row.scrollIntoView({block:"nearest"});
  }

  function openList(control) {
    closeList();
    const editable = control instanceof HTMLInputElement;
    options = editable
      ? Array.from(document.getElementById(control.dataset.suggestions).options).filter(o => o.value.includes(control.value.toLowerCase()))
      : Array.from(control.options);
    if (!options.length) return;
    field = control;
    typed = "";
    if (!editable) changes.observe(field, {childList:true, subtree:true, attributes:true,
      attributeFilter:["disabled", "label", "value"]});
    field.focus({preventScroll:true});
    if (field.getBoundingClientRect().bottom + 140 > visualViewport.offsetTop + visualViewport.height) {
      field.scrollIntoView({block:"center", inline:"nearest"});
    }
    list.replaceChildren(...options.map((option, i) => {
      const row = document.createElement("div");
      row.id = "choice-" + i;
      row.dataset.index = i;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", String(option.selected));
      row.setAttribute("aria-disabled", String(option.disabled));
      row.textContent = option.label;
      return row;
    }));
    field.setAttribute("aria-controls", list.id);
    field.setAttribute("aria-expanded", "true");
    (field.closest("dialog, .menu") || document.body).append(list);
    list.showPopover();
    positionList();
    if (!field) return;
    sizes.observe(field);
    sizes.observe(document.body);
    layout.observe(document.body, {childList:true, subtree:true, attributes:true, characterData:true});
    highlight(editable ? -1 : field.selectedIndex);
  }

  function choose(index) {
    const option = options[index];
    if (!option || option.disabled) return;
    const control = field;
    closeList();
    if (control.value === option.value) return;
    control.value = option.value;
    control.dispatchEvent(new Event("input", {bubbles:true}));
    control.dispatchEvent(new Event("change", {bubbles:true}));
  }

  document.addEventListener("scroll", schedulePosition, true);
  window.addEventListener("resize", schedulePosition);
  visualViewport.addEventListener("scroll", schedulePosition);
  visualViewport.addEventListener("resize", schedulePosition);
  list.onpointerdown = event => event.stopPropagation();
  list.onmousedown = event => event.preventDefault();
  list.onclick = event => {
    event.stopPropagation();
    if (event.target !== list) choose(Number(event.target.dataset.index));
  };
  document.addEventListener("pointerdown", event => {
    if (field && event.target !== field) closeList();
  });
  document.addEventListener("mousedown", event => {
    if (event.target.matches(selector) && event.target instanceof HTMLSelectElement) event.preventDefault();
  });
  document.addEventListener("click", event => {
    const control = event.target;
    if (!control.matches(selector)) return;
    event.preventDefault();
    if (field === control) closeList();
    else openList(control);
  });
  document.addEventListener("focusout", event => {
    if (event.target === field) closeList();
  });
  document.addEventListener("input", event => {
    if (event.target.matches("input[data-suggestions]") && event.isTrusted && !event.isComposing) openList(event.target);
  });
  document.addEventListener("keydown", event => {
    const control = event.target;
    if (!control.matches(selector) || event.isComposing) return;
    const editable = control instanceof HTMLInputElement;
    const key = event.key;
    if (field && key === "Escape") {
      closeList();
    } else if (key === "Enter" || (!editable && (key === " " || key === "F4"))) {
      if (field) {
        if (active < 0) closeList();
        else choose(active);
      } else if (!editable) openList(control);
      else return;
    } else if (["ArrowDown", "ArrowUp"].includes(key) || (field && !editable && ["Home", "End"].includes(key))) {
      if (!field) openList(control);
      if (field) {
        const step = key === "ArrowUp" || key === "End" ? -1 : 1;
        let i = key === "Home" ? 0 : key === "End" || (active < 0 && step < 0) ? options.length - 1 : active + step;
        while (options[i]?.disabled) i += step;
        if (options[i]) highlight(i);
      }
    } else if (field && !editable && key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
      // Native type-ahead commits immediately, bypassing Escape to cancel.
      typed = (event.timeStamp - typedAt < 700 ? typed : "") + key.toLowerCase();
      typedAt = event.timeStamp;
      const match = options.findIndex(o => !o.disabled && o.label.toLowerCase().startsWith(typed));
      if (match >= 0) highlight(match);
    } else if (!field || editable || !["ArrowLeft", "ArrowRight", "PageUp", "PageDown"].includes(key)) return;
    event.preventDefault();
    event.stopPropagation();
  }, true);
  window.agpmDropdowns = true;
}
