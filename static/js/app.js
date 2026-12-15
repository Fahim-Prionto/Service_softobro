(function () {
  const side = document.querySelector(".side");
  const toggle = document.querySelector(".sidebar-toggle");
  const backdrop = document.querySelector(".sidebar-backdrop");
  if (toggle && side && backdrop) {
    const close = () => { side.classList.remove("open"); backdrop.classList.remove("open"); toggle.setAttribute("aria-expanded", "false"); };
    toggle.addEventListener("click", () => {
      const open = !side.classList.contains("open");
      side.classList.toggle("open", open); backdrop.classList.toggle("open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    backdrop.addEventListener("click", close);
  }
  const path = window.location.pathname;
  document.querySelectorAll(".side nav a[data-nav]").forEach(link => {
    const key = link.dataset.nav;
    if ((key === "dashboard" && path === "/") || (key !== "dashboard" && path.startsWith("/" + key + "/"))) link.classList.add("active");
  });
  const $ = id => document.getElementById(id);
  const get = async url => (await fetch(url, {credentials: "same-origin"})).json();
  function fill(sel, items, blank, autoPick) {
    const keep = sel.value;
    sel.innerHTML = "";
    sel.add(new Option(blank, ""));
    items.forEach(i => sel.add(new Option(i.label, i.id)));
    if ([...sel.options].some(o => o.value === keep)) sel.value = keep;
    else if (autoPick && items.length === 1) sel.value = items[0].id;
  }
  function fillMulti(sel, items) {
    const keep = new Set([...sel.selectedOptions].map(option => option.value));
    sel.innerHTML = "";
    items.forEach(item => {
      const option = new Option(item.label, item.id);
      option.selected = keep.has(String(item.id));
      sel.add(option);
    });
  }

  // ---- Division > District > Upazila (client form, add-member form)
  const role = $("id_role"), div = $("id_division"), dist = $("id_district"), upa = $("id_upazila"),
    assignedUpazilas = $("id_assigned_upazilas"), parent = $("id_reports_to");
  const row = n => document.querySelector('[data-field="' + n + '"]');
  let loadAssignedUpazilas = () => {};
  let loadDistricts = () => {};
  if (div && dist && upa) {
    const loadUpazilas = async () => fill(upa, dist.value ? await get("/geo/upazilas/?district=" + dist.value) : [], "---------");
    loadAssignedUpazilas = async () => {
      if (!assignedUpazilas) return;
      const url = role && role.value === "DISTRICT_SALES"
        ? (dist.value ? "/geo/upazilas/?district=" + dist.value : "")
        : (div.value ? "/geo/upazilas/?division=" + div.value : "");
      fillMulti(assignedUpazilas, url ? await get(url) : []);
    };
    loadDistricts = async () => {
      fill(dist, div.value ? await get("/geo/districts/?division=" + div.value) : [], "---------");
      loadUpazilas();
      loadAssignedUpazilas();
    };
    div.addEventListener("change", loadDistricts);
    dist.addEventListener("change", () => { loadUpazilas(); loadAssignedUpazilas(); });
    loadDistricts();
  }
  // ---- Add-member form: role decides which area fields show and who can be the manager
  if (role && parent) {
    const toggle = () => {
      const r = role.value;
      row("division").style.display = r ? "" : "none";
      row("district").style.display = (r === "DISTRICT_SALES" || r === "UPAZILA_SALES") ? "" : "none";
      row("upazila").style.display = r === "UPAZILA_SALES" ? "" : "none";
      if (row("assigned_upazilas")) {
        row("assigned_upazilas").style.display = (r === "DIV_SALES" || r === "DISTRICT_SALES") ? "" : "none";
      }
    };
    const loadParents = async () => fill(parent, role.value ? await get("/users/parents/?role=" + role.value) : [], "---------", true);
    role.addEventListener("change", () => {
      toggle();
      loadParents();
      if (div && (role.value === "DISTRICT_SALES" || role.value === "DIV_SALES")) loadDistricts();
    });
    toggle(); loadParents();
  }

  // ---- GPS capture for forms marked data-geo-form
  document.querySelectorAll("[data-geo-form]").forEach(form => {
    const set = (k, v) => form.querySelectorAll('[data-geo="' + k + '"]').forEach(e => e.value = v);
    const status = form.querySelector("[data-geo-status]"), btns = form.querySelectorAll("[data-needs-geo]");
    function locate() {
      status.textContent = "Getting your location...";
      if (!navigator.geolocation) { status.textContent = "This browser does not support location."; return; }
      navigator.geolocation.getCurrentPosition(p => {
        set("lat", p.coords.latitude.toFixed(6)); set("lng", p.coords.longitude.toFixed(6));
        set("acc", Math.round(p.coords.accuracy));
        status.textContent = "Location captured (accuracy about " + Math.round(p.coords.accuracy) + " m)";
        btns.forEach(b => b.disabled = false);
      }, e => { status.textContent = "Could not get location (" + e.message + "). Allow location access, then press Retry."; },
      {enableHighAccuracy: true, timeout: 20000, maximumAge: 0});
    }
    form.querySelector("[data-geo-retry]").addEventListener("click", locate);
    locate();
  });

  // ---- Shrink photos in the browser (max 1280 px, JPEG) to save mobile data
  document.querySelectorAll("input[type=file][data-compress]").forEach(inp => inp.addEventListener("change", async () => {
    const out = new DataTransfer();
    for (const f of inp.files) {
      try {
        const bmp = await createImageBitmap(f);
        const s = Math.min(1, 1280 / Math.max(bmp.width, bmp.height));
        const c = document.createElement("canvas");
        c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
        c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
        const blob = await new Promise(r => c.toBlob(r, "image/jpeg", 0.72));
        out.items.add(new File([blob], f.name.replace(/\.\w+$/, "") + ".jpg", {type: "image/jpeg"}));
      } catch (e) { out.items.add(f); }
    }
    inp.files = out.files;
  }));
})();
