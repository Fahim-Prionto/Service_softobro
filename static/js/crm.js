document.addEventListener("dragstart", event => {
  const handle = event.target.closest(".crm-drag-handle");
  if (!handle) return;
  const lead = handle.closest("[data-crm-lead]");
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/plain", lead.dataset.crmLead);
});

document.addEventListener("dragover", event => {
  const column = event.target.closest("[data-crm-stage]");
  if (!column) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "move";
  column.classList.add("crm-drop-target");
});

document.addEventListener("dragleave", event => {
  const column = event.target.closest("[data-crm-stage]");
  if (column && !column.contains(event.relatedTarget)) {
    column.classList.remove("crm-drop-target");
  }
});

document.addEventListener("drop", event => {
  const column = event.target.closest("[data-crm-stage]");
  if (!column) return;
  event.preventDefault();
  column.classList.remove("crm-drop-target");
  const leadId = event.dataTransfer.getData("text/plain");
  const lead = document.querySelector(`[data-crm-lead="${leadId}"]`);
  const form = lead && lead.querySelector(".crm-card-form");
  const status = form && form.querySelector('[name="status"]');
  if (!status || status.value === column.dataset.crmStage) return;
  status.value = column.dataset.crmStage;
  form.requestSubmit();
});
