const state = {
  labels: { supported: "已有证据", partial: "部分匹配", missing: "暂缺证据", unknown: "待确认" },
  currentTaskId: null,
  jobDocumentId: null,
  resumeDocumentId: null,
  jobReportId: null,
  mode: "mock",
  currentGapReportId: null,
  lastEventSequence: 0,
  analysisMode: "jd",
  selectedRoleId: null,
  roles: [],
  roleEvidence: [],
  selectionEpoch: 0,
  analysisController: null,
  liveModeAllowed: false,
};

const $ = (selector) => document.querySelector(selector);
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

if ("IntersectionObserver" in window && !reducedMotion.matches) {
  const revealObserver = new IntersectionObserver((entries, observer) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add("is-visible");
      observer.unobserve(entry.target);
    });
  }, { threshold: 0.08, rootMargin: "0px 0px -24px 0px" });
  document.querySelectorAll(".reveal").forEach((element) => revealObserver.observe(element));
  document.documentElement.classList.add("motion-ready");
}

document.addEventListener("click", (event) => {
  if (reducedMotion.matches) return;
  const button = event.target.closest("button");
  if (!button || button.disabled) return;
  const rect = button.getBoundingClientRect();
  const ripple = document.createElement("span");
  ripple.className = "button-ripple";
  ripple.style.left = `${event.clientX ? event.clientX - rect.left : rect.width / 2}px`;
  ripple.style.top = `${event.clientY ? event.clientY - rect.top : rect.height / 2}px`;
  button.appendChild(ripple);
  ripple.addEventListener("animationend", () => ripple.remove(), { once: true });
});

const heroVisual = $(".hero-visual");
if (heroVisual && window.matchMedia("(hover: hover)").matches && !reducedMotion.matches) {
  heroVisual.addEventListener("pointermove", (event) => {
    const rect = heroVisual.getBoundingClientRect();
    heroVisual.style.setProperty("--tilt-y", `${((event.clientX - rect.left) / rect.width - .5) * 8}deg`);
    heroVisual.style.setProperty("--tilt-x", `${(.5 - (event.clientY - rect.top) / rect.height) * 8}deg`);
  });
  heroVisual.addEventListener("pointerleave", () => {
    heroVisual.style.setProperty("--tilt-x", "0deg");
    heroVisual.style.setProperty("--tilt-y", "0deg");
  });
}

function setStep(number) {
  document.querySelectorAll(".step").forEach((step, index) => {
    step.classList.toggle("is-current", index + 1 === number);
  });
}

function disableLiveMode(label = "Live（当前不可用）") {
  const liveOption = $("#mode option[value='live']");
  liveOption.disabled = true;
  $("#mode").value = "mock";
  liveOption.textContent = label;
}

function invalidateCurrentSelection({ clearFiles = false } = {}) {
  state.selectionEpoch += 1;
  if (state.analysisController) state.analysisController.abort();
  state.analysisController = null;
  state.jobDocumentId = null;
  state.resumeDocumentId = null;
  state.jobReportId = null;
  state.currentTaskId = null;
  state.currentGapReportId = null;
  state.lastEventSequence = 0;
  state.roleEvidence = [];
  $("#review").hidden = true;
  $("#result").hidden = true;
  $("#task-controls").hidden = true;
  $("#event-log").innerHTML = "";
  if (clearFiles) {
    ["#job-file", "#resume-file"].forEach((selector) => {
      const input = $(selector);
      input.value = "";
      input.closest(".file-field").classList.remove("is-ready");
    });
    $("#job-file-name").textContent = "TXT、Markdown 或文字型 PDF";
    $("#resume-file-name").textContent = "建议先使用 Markdown 简历";
  }
}

function setAnalysisMode(mode) {
  if (state.analysisMode === mode) return;
  invalidateCurrentSelection({ clearFiles: true });
  state.analysisMode = mode;
  state.selectedRoleId = null;
  $("#role-select").value = "";
  $("#role-search").value = "";
  const byRole = mode === "role";
  $("#choose-jd-mode").classList.toggle("is-active", !byRole);
  $("#choose-role-mode").classList.toggle("is-active", byRole);
  $("#choose-jd-mode").setAttribute("aria-pressed", String(!byRole));
  $("#choose-role-mode").setAttribute("aria-pressed", String(byRole));
  $("#preset-role-panel").hidden = !byRole;
  $("#job-upload-field").hidden = byRole;
  $(".input-panel").classList.toggle("is-role-mode", byRole);
  if (byRole || !state.liveModeAllowed) {
    disableLiveMode(byRole ? "Live（岗位画像流程仅支持 Mock）" : "Live（当前不可用）");
  } else {
    const liveOption = $("#mode option[value='live']");
    liveOption.disabled = false;
    liveOption.textContent = "Live（调用 DeepSeek）";
  }
  $("#analyze-label").textContent = byRole ? "生成岗位参考" : "提取岗位要求";
  setStatus(byRole ? "选择一个预设实习岗位并上传简历。" : "请上传岗位描述和简历。旧选择已清空。");
  if (byRole) loadRoles().catch((error) => setStatus(error.message || "暂时无法读取预设岗位。", true));
}

function showSelectedFile(inputSelector, labelSelector, defaultText) {
  const input = $(inputSelector);
  const label = $(labelSelector);
  input.addEventListener("change", () => {
    const file = input.files[0];
    label.textContent = file ? `${file.name}（${Math.ceil(file.size / 1024)} KB）` : defaultText;
    input.closest(".file-field").classList.toggle("is-ready", Boolean(file));
  });
}

showSelectedFile("#job-file", "#job-file-name", "TXT、Markdown 或文字型 PDF");
showSelectedFile("#resume-file", "#resume-file-name", "建议先使用 Markdown 简历");

function setStatus(message, error = false) {
  const element = $("#status");
  element.textContent = window.redactForDisplay ? window.redactForDisplay(message) : message;
  element.classList.toggle("error", error);
  element.parentElement.classList.toggle("is-error", error);
  element.parentElement.classList.toggle("is-busy", !error && /正在|进行中|恢复/.test(message));
}

async function loadAppConfig() {
  try {
    const response = await fetch("/app-config");
    if (!response.ok) {
      disableLiveMode("Live（配置读取失败，已关闭）");
      return;
    }
    const config = await response.json();
    state.liveModeAllowed = Boolean(config.allow_live_mode);
    if (!state.liveModeAllowed) {
      disableLiveMode("Live（当前部署已关闭）");
    }
  } catch {
    disableLiveMode("Live（配置读取失败，已关闭）");
    setStatus("无法读取部署配置，当前仍可使用 Mock 模式。", true);
  }
}

async function loadRoles() {
  const roles = await getJson("/roles");
  state.roles = roles;
  const select = $("#role-select");
  const previous = state.selectedRoleId;
  select.innerHTML = '<option value="">请选择系统预设岗位</option>';
  roles.forEach((role) => {
    const option = document.createElement("option");
    option.value = role.id;
    option.textContent = `${role.name}（实习 · ${role.sample_count} 条有效样本${role.available ? "" : " · 暂不可用"}）`;
    option.dataset.search = `${role.name} ${role.id}`.toLocaleLowerCase();
    select.appendChild(option);
  });
  if (previous && roles.some((role) => role.id === previous)) select.value = previous;
  updateRoleAvailability(select.value);
}

function updateRoleAvailability(roleId) {
  const output = $("#role-availability");
  const role = state.roles.find((item) => item.id === roleId);
  output.classList.toggle("is-warning", Boolean(role && (!role.available || role.warning)));
  if (!role) {
    output.textContent = "首批岗位仅有系统预设选项；请选择后查看样本状态。";
    return;
  }
  const count = `近 60 天有效样本 ${role.sample_count} 条，覆盖 ${role.company_count} 家企业；发布时间未知的职位另计 ${role.unknown_date_count} 条。`;
  output.textContent = role.available
    ? `${count} 最近成功更新：${role.updated_at ? formatReportDate(role.updated_at) : "未知"}。${role.warning ? ` 警告：${role.warning}` : ""}`
    : `${count} 暂不可用：${role.reason || "当前样本未达到试运行门槛。"}`;
}

$("#choose-jd-mode").addEventListener("click", () => setAnalysisMode("jd"));
$("#choose-role-mode").addEventListener("click", () => setAnalysisMode("role"));
$("#role-select").addEventListener("change", (event) => {
  const roleId = event.target.value || null;
  if (state.selectedRoleId !== roleId) invalidateCurrentSelection();
  state.selectedRoleId = roleId;
  updateRoleAvailability(roleId);
});
$("#role-search").addEventListener("input", (event) => {
  const query = event.target.value.trim().toLocaleLowerCase();
  Array.from($("#role-select").options).forEach((option, index) => {
    option.hidden = index > 0 && query && !option.dataset.search.includes(query);
  });
});

async function postDocument(file, kind) {
  const form = new FormData();
  form.append("file", file);
  form.append("kind", kind);
  const response = await fetch("/documents", { method: "POST", body: form, signal: state.analysisController?.signal });
  if (!response.ok) throw new Error((await response.json()).detail || "文档上传失败");
  return response.json();
}

async function cleanupUploadedDocuments(documentIds) {
  await Promise.all(documentIds.map(async (documentId) => {
    try {
      await getJson(`/documents/${documentId}`, { method: "DELETE" });
    } catch {
      // A created report or task may already reference the document; retain it for recovery.
    }
  }));
}

async function getJson(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let detail = "请求失败";
    try { detail = (await response.json()).detail || detail; } catch {}
    throw new Error(detail);
  }
  return response.status === 204 ? null : response.json();
}

function reviewItemMarkup(item, index) {
  const roleEvidence = state.roleEvidence.find((entry) => (
    entry.is_requirement !== false && entry.requirement_name === item.name && entry.source_quote === item.source_quote
  ));
  const evidenceMarkup = roleEvidence ? `
        <div class="role-review-banner role-evidence-summary">
          <strong>招聘样本参考：</strong>${roleEvidence.mention_job_count}/${roleEvidence.sample_count} 条有效职位提到该技能，覆盖 ${roleEvidence.company_count} 家企业。明确要求 ${roleEvidence.required_job_count} 条、加分项 ${roleEvidence.preferred_job_count} 条、明确标为可选 ${roleEvidence.optional_job_count} 条、任选其一组合 ${roleEvidence.alternative_job_count} 条；综合重要性仍标为“未确定”。
          <span class="role-evidence-summary">${roleEvidence.evidence.filter((source) => source.kind !== "company_intro").slice(0, 3).map((source) => `<a href="${escapeHtml(source.source_url)}" target="_blank" rel="noreferrer">${escapeHtml(source.company)} · ${escapeHtml(source.title)} · ${escapeHtml(source.published_at || "日期未知")}</a>：${escapeHtml(source.quote)}`).join("<br />")}</span>
        </div>` : "";
  return `
      <article class="review-item" data-index="${index}">
        <div class="review-item-head">
          <strong>要求 ${index + 1}</strong>
          <span class="review-quote">原文：${escapeHtml(item.source_quote || "待填写")}</span>
          <button class="review-remove secondary" type="button">删除</button>
        </div>
        ${evidenceMarkup}
        <div class="review-fields">
          <label>名称<input data-field="name" value="${escapeHtml(item.name)}" /></label>
          <label>类别<input data-field="category" value="${escapeHtml(item.category)}" /></label>
          <label>重要程度<select data-field="importance">
            ${["must_have", "preferred", "unknown"].map((value) => `<option value="${value}" ${value === item.importance ? "selected" : ""}>${value}</option>`).join("")}
          </select></label>
          <label class="wide">描述<textarea data-field="description" rows="2">${escapeHtml(item.description)}</textarea></label>
          <label class="wide">来源原文（必须保留在岗位描述中）<input data-field="source_quote" value="${escapeHtml(item.source_quote)}" /></label>
        </div>
      </article>`;
}

function renumberReviewItems() {
  document.querySelectorAll(".review-item").forEach((item, index) => {
    item.dataset.index = index;
    item.querySelector("strong").textContent = `要求 ${index + 1}`;
  });
}

function bindReviewRemoveButtons() {
  document.querySelectorAll(".review-remove").forEach((button) => {
    button.addEventListener("click", () => {
      const items = document.querySelectorAll(".review-item");
      if (items.length <= 1) {
        setStatus("至少保留一条岗位要求。", true);
        return;
      }
      button.closest(".review-item").remove();
      renumberReviewItems();
      setStatus("已删除一条待确认要求。");
    });
  });
}

function appendReviewRequirement() {
  const item = {
    name: "",
    category: "technical",
    description: "",
    importance: "must_have",
    source_quote: "",
  };
  const container = $("#review-requirements");
  const wrapper = document.createElement("div");
  wrapper.innerHTML = reviewItemMarkup(item, container.querySelectorAll(".review-item").length);
  const article = wrapper.firstElementChild;
  container.appendChild(article);
  bindReviewRemoveButtons();
  article.querySelector("[data-field='name']").focus();
  setStatus("已新增岗位要求，请填写名称、描述和岗位原文。");
}

function renderReview(report) {
  const analysis = report.analysis;
  state.roleEvidence = Array.isArray(report.role_evidence) ? report.role_evidence : [];
  const roleBased = Boolean(report.profile_version_id);
  $("#review-intro").textContent = roleBased
    ? "规则聚合结果来自多家企业近期实习岗位样本。你可以编辑个人报告中的要求；样本统计保持原样，并在报告中标记修改。"
    : "模型提取的内容只是草稿。你可以修改名称、描述和重要程度，确认后再和简历进行匹配。";
  $("#role-review-banner").hidden = !roleBased;
  if (roleBased) {
    $("#role-review-banner").innerHTML = `<strong>实习岗位招聘样本画像 · ${escapeHtml(formatReportDate(report.profile_updated_at || report.created_at))}</strong><br />基于 ${escapeHtml(state.roles.find((role) => role.id === report.role_id)?.name || analysis.role_title)} 的 ${escapeHtml(Math.max(...state.roleEvidence.filter((item) => item.is_requirement !== false).map((item) => item.sample_count), 0))} 条有效职位样本聚合。技能频率只表示样本提及情况，不代表录取概率、模型置信度或统一硬性要求。来源原句已按职位链接展示。`;
  }
  $("#review-requirements").innerHTML = `
    <label class="review-summary">岗位名称
      <input id="review-role-title" value="${escapeHtml(analysis.role_title)}" />
    </label>
    <label class="review-summary">岗位概括
      <textarea id="review-summary" rows="2">${escapeHtml(analysis.summary)}</textarea>
    </label>
    ${analysis.requirements.map(reviewItemMarkup).join("")}`;
  bindReviewRemoveButtons();
  $("#review").hidden = false;
  setStep(2);
}

function collectReviewedRequirements() {
  const requirements = Array.from(document.querySelectorAll(".review-item")).map((item) => {
    const value = (field) => item.querySelector(`[data-field='${field}']`).value.trim();
    return {
      name: value("name"),
      category: value("category"),
      description: value("description"),
      importance: value("importance"),
      source_quote: value("source_quote"),
      confidence: 1,
    };
  });
  return {
    role_title: $("#review-role-title").value.trim(),
    summary: $("#review-summary").value.trim(),
    requirements,
    missing_information: [],
  };
}

async function waitForTask(taskId, options = {}) {
  const { signal, epoch } = options;
  const assertCurrent = () => {
    if (signal?.aborted || (epoch !== undefined && epoch !== state.selectionEpoch)) {
      throw new DOMException("分析选择已更改，旧任务结果已丢弃。", "AbortError");
    }
  };
  state.currentTaskId = taskId;
  state.lastEventSequence = 0;
  $("#event-log").innerHTML = "";
  $("#task-controls").hidden = false;
  $("#cancel-task").hidden = false;
  $("#retry-task").hidden = true;
  let clientGuardDeadline = Date.now() + 15 * 60 * 1000;
  while (true) {
    assertCurrent();
    const task = await getJson(`/tasks/${taskId}`, { signal });
    assertCurrent();
    const serverDeadline = task.deadline_at ? Date.parse(task.deadline_at) : NaN;
    if (Number.isFinite(serverDeadline)) {
      clientGuardDeadline = Math.max(clientGuardDeadline, serverDeadline + 10000);
    }
    const eventsResponse = await fetch(`/tasks/${taskId}/events?after_sequence=${state.lastEventSequence}`, { signal });
    if (eventsResponse.ok) renderEvents(await eventsResponse.json());
    if (task.status === "succeeded") {
      $("#cancel-task").hidden = true;
      $("#retry-task").hidden = true;
      return task;
    }
    if (task.status === "cancelled") {
      $("#cancel-task").hidden = true;
      throw new Error("任务已取消");
    }
    if (task.status === "failed") {
      $("#cancel-task").hidden = true;
      $("#retry-task").hidden = false;
      throw new Error(task.error_message || "任务失败");
    }
    if (Date.now() > clientGuardDeadline) {
      throw new Error("任务等待时间过长，但后台任务可能仍在运行；请刷新页面恢复任务状态");
    }
    setStatus(`任务进行中：${task.current_step}（第 ${task.step_index} 阶段）`);
    await new Promise((resolve) => window.setTimeout(resolve, 500));
  }
}

async function restoreActiveTask() {
  const tasks = await getJson("/tasks?active_only=true");
  if (!tasks.length) return;
  const task = tasks[0];
  if (tasks.length > 1) {
    setStatus(`发现 ${tasks.length} 个未完成任务，当前先恢复最新任务。其他任务仍会在后台继续执行。`);
  }
  state.jobDocumentId = task.job_document_id;
  state.resumeDocumentId = task.resume_document_id;
  state.jobReportId = task.checkpoint?.job_report_id || null;
  setStatus("发现未完成任务，正在恢复任务状态……");
  try {
    const completed = await waitForTask(task.id);
    if (completed.status === "succeeded" && completed.result_gap_report_id) {
      const report = await getJson(`/gap-reports/${completed.result_gap_report_id}`);
      $("#review").hidden = true;
      renderReport(report);
      setStatus("已恢复并打开未完成任务的分析结果。");
    }
  } catch (error) {
    setStatus(error.message || "恢复任务失败，请查看历史记录。", true);
  }
}

function renderEvents(events) {
  const list = $("#event-log");
  events.forEach((event) => {
    const item = document.createElement("li");
    item.textContent = `${event.event_type} · ${event.created_at}`;
    list.appendChild(item);
    state.lastEventSequence = Math.max(state.lastEventSequence, event.sequence);
  });
}

function renderReport(report) {
  const analysis = report.analysis;
  const supported = analysis.items.filter((item) => item.status === "supported").length;
  const mustHaveItems = analysis.items.filter((item) => item.importance === "must_have");
  const supportedMustHave = mustHaveItems.filter((item) => item.status === "supported").length;
  const unknown = analysis.items.filter((item) => item.status === "unknown").length;
  state.currentGapReportId = report.id;
  $("#role-title").textContent = window.redactForDisplay ? window.redactForDisplay(analysis.role_title) : analysis.role_title;
  $("#summary").textContent = window.redactForDisplay ? window.redactForDisplay(analysis.summary) : analysis.summary;
  $("#legacy-warning").hidden = Number(report.contract_version || 1) >= 2;
  $("#score").innerHTML = `
    <div class="score-metric"><strong>${supported}/${analysis.items.length}</strong><small>已有证据</small></div>
    <div class="score-metric"><strong>${supportedMustHave}/${mustHaveItems.length}</strong><small>关键要求</small></div>
    <div class="score-metric"><strong>${unknown}</strong><small>待确认</small></div>`;
  $("#export-report").href = `/gap-reports/${report.id}/export`;
  const hasRoleProfile = Boolean(report.role_id);
  $("#role-profile-info").hidden = !hasRoleProfile;
  if (hasRoleProfile) {
    $("#role-profile-meta").textContent = `近 60 天样本 ${report.profile_sample_count || 0} 条，覆盖 ${report.profile_company_count || 0} 家企业；画像版本 ${String(report.profile_version_id || "未知").slice(0, 8)}，更新于 ${report.profile_updated_at ? formatReportDate(report.profile_updated_at) : "未知"}。`;
    $("#role-profile-edited").hidden = !report.profile_user_edited;
  } else {
    $("#role-profile-edited").hidden = true;
  }
  $("#items").innerHTML = analysis.items.map((item, index) => `
    <article class="item ${item.status}" style="--delay: ${Math.min(index * 45, 360)}ms">
      <button class="item-toggle" type="button" aria-expanded="true" aria-controls="evidence-${index}">
        <span class="item-title">${escapeHtml(item.requirement_name)}</span><span class="badge">${state.labels[item.status] || item.status}</span><span class="item-chevron" aria-hidden="true">⌄</span>
      </button>
      <div class="item-body-wrap" id="evidence-${index}"><div class="item-body">
        <p class="quote"><strong>岗位：</strong>${escapeHtml(item.requirement_quote)}</p>
        <p class="quote"><strong>简历：</strong>${escapeHtml(item.evidence_quote || "未找到直接证据")}</p>
        <p class="quote">${escapeHtml(item.assessment)}</p>
        <p class="quote next-action"><strong>下一步：</strong>${escapeHtml(item.next_action)}</p>
      </div></div>
    </article>`).join("");
  $("#action-plan").innerHTML = analysis.action_plan.map((action, index) => `
    <li class="plan-item" style="--delay: ${index * 85}ms">
      <span class="plan-number" aria-hidden="true">${String(action.week).padStart(2, "0")}</span>
      <div class="plan-content"><strong>第 ${action.week} 周 · ${escapeHtml(action.title)}</strong>
        <p>${escapeHtml(action.goal)}</p>
        <p><b>步骤：</b>${action.steps.map(escapeHtml).join("；")}</p>
        <p><b>产出物：</b>${escapeHtml(action.deliverable)}</p>
        <p><b>验收：</b>${escapeHtml(action.acceptance_criteria)}</p>
        <p><b>关联差距：</b>${action.related_gap_names.map(escapeHtml).join("、")}</p>
      </div>
    </li>`).join("");
  const suggestions = Array.isArray(report.role_suggestions) ? report.role_suggestions.slice(0, 3) : [];
  $("#role-suggestions-panel").hidden = suggestions.length === 0;
  $("#role-suggestion-list").innerHTML = suggestions.map((item, index) => `
    <article class="role-suggestion">
      <h4>${index + 1}. ${escapeHtml(item.requirement_name)} · ${escapeHtml(state.labels[item.status] || item.status)}</h4>
      <p class="role-sample-basis"><strong>样本依据：</strong>${escapeHtml(item.sample_basis)}</p>
      <p><strong>简历证据：</strong>${escapeHtml(item.resume_evidence)}</p>
      <p><strong>建议位置：</strong>${escapeHtml(item.suggested_location)}</p>
      <p><strong>优化建议：</strong>${escapeHtml(item.suggestion)}</p>
      <p><strong>验证方式：</strong>${escapeHtml(item.verification)}</p>
      <ul class="role-suggestion-sources">${item.sources.map((source) => `<li><a href="${escapeHtml(source.source_url)}" target="_blank" rel="noreferrer">${escapeHtml(source.company)} · ${escapeHtml(source.title)} · ${escapeHtml(source.published_at || "日期未知")}</a>：${escapeHtml(source.quote)}</li>`).join("")}</ul>
    </article>`).join("");
  $("#result").hidden = false;
  setStep(3);
}

$("#items").addEventListener("click", (event) => {
  const toggle = event.target.closest(".item-toggle");
  if (!toggle) return;
  const card = toggle.closest(".item");
  const collapsed = card.classList.toggle("is-collapsed");
  toggle.setAttribute("aria-expanded", String(!collapsed));
  card.querySelector(".item-body-wrap").setAttribute("aria-hidden", String(collapsed));
});

function formatReportDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString("zh-CN", { year: "numeric", month: "short", day: "numeric" });
}

async function loadHistory() {
  const reports = await getJson("/gap-reports");
  const list = $("#history-list");
  if (!reports.length) {
    list.innerHTML = '<p class="empty-state">还没有分析记录。完成第一次分析后会显示在这里。</p>';
    return;
  }
  list.innerHTML = reports.map((report) => `
    <article class="history-card ${state.currentGapReportId === report.id ? "is-active" : ""}">
      <button class="history-open" data-report-id="${escapeHtml(report.id)}" type="button">
        <strong>${escapeHtml(report.role_title)}</strong>
         <span>${escapeHtml(formatReportDate(report.created_at))} · ${report.item_count} 项要求 · ${escapeHtml(report.mode)}${Number(report.contract_version || 1) < 2 ? " · 旧规则" : ""}</span>
        <small>${escapeHtml(report.summary)}</small>
      </button>
       <button class="history-delete danger-button" data-report-id="${escapeHtml(report.id)}" type="button">删除报告</button>
       <button class="history-delete-data danger-button" data-report-id="${escapeHtml(report.id)}" type="button">删报告和源数据</button>
    </article>`).join("");
  list.querySelectorAll(".history-open").forEach((button) => button.addEventListener("click", async () => {
    try {
      renderReport(await getJson(`/gap-reports/${button.dataset.reportId}`));
      list.querySelectorAll(".history-card").forEach((card) => card.classList.remove("is-active"));
      button.closest(".history-card").classList.add("is-active");
      $("#result").scrollIntoView({ behavior: "smooth", block: "start" });
      setStatus("已打开历史分析报告。");
    } catch (error) { setStatus(error.message, true); }
  }));
  list.querySelectorAll(".history-delete").forEach((button) => button.addEventListener("click", async () => {
    if (!window.confirm("确定删除这份分析报告吗？源文件和岗位抽取记录会保留。")) return;
    try {
      await getJson(`/gap-reports/${button.dataset.reportId}`, { method: "DELETE" });
      if (state.currentGapReportId === button.dataset.reportId) $("#result").hidden = true;
      await loadHistory();
      setStatus("分析报告已删除。");
    } catch (error) { setStatus(error.message, true); }
  }));
  list.querySelectorAll(".history-delete-data").forEach((button) => button.addEventListener("click", async () => {
    if (!window.confirm("确定删除这份报告和未被其他分析或任务引用的源文件吗？任务历史会保留，此操作不可撤销。")) return;
    try {
      await getJson(`/gap-reports/${button.dataset.reportId}/data`, { method: "DELETE" });
      if (state.currentGapReportId === button.dataset.reportId) {
        $("#result").hidden = true;
        state.currentGapReportId = null;
      }
      await loadHistory();
      setStatus("报告和可清理的源数据已删除。共享源文件会被保留。");
    } catch (error) { setStatus(error.message, true); }
  }));
}

function escapeHtml(value) {
  const displayValue = window.redactForDisplay ? window.redactForDisplay(value) : value;
  return String(displayValue).replace(/[&<>'"]/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[character]);
}

$("#analyze").addEventListener("click", async () => {
  const resumeFile = $("#resume-file").files[0];
  const roleBased = state.analysisMode === "role";
  const jobFile = roleBased ? null : $("#job-file").files[0];
  state.mode = $("#mode").value;
  if (!resumeFile) return setStatus("请先选择简历。", true);
  if (!roleBased && !jobFile) return setStatus("请先选择岗位描述。", true);
  if (roleBased) {
    const role = state.roles.find((item) => item.id === state.selectedRoleId);
    if (!role) return setStatus("请从系统预设列表中选择岗位。", true);
    if (!role.available) return setStatus(role.reason || "该岗位当前没有可用的招聘样本。", true);
  }
  setStep(1);
  const button = $("#analyze");
  button.disabled = true;
  $("#result").hidden = true;
  const uploadedDocumentIds = [];
  const epoch = state.selectionEpoch;
  const controller = new AbortController();
  state.analysisController = controller;
  const assertCurrent = () => {
    if (controller.signal.aborted || epoch !== state.selectionEpoch) {
      throw new DOMException("分析选择已更改，旧结果已丢弃。", "AbortError");
    }
  };
  try {
    setStatus(roleBased ? "正在读取简历……" : "正在读取两份文档……");
    let job = null;
    if (!roleBased) {
      job = await postDocument(jobFile, "job_description");
      uploadedDocumentIds.push(job.id);
      assertCurrent();
    }
    const resume = await postDocument(resumeFile, "resume");
    uploadedDocumentIds.push(resume.id);
    assertCurrent();
    state.resumeDocumentId = resume.id;
    let detail;
    if (roleBased) {
      setStatus("正在读取已发布的岗位样本画像（规则聚合，不调用模型）……");
      detail = await getJson("/role-reports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role_id: state.selectedRoleId, mode: state.mode }),
        signal: controller.signal,
      });
      assertCurrent();
      job = { id: detail.job_document_id };
    } else {
      setStatus(state.mode === "live" ? "正在提取岗位要求……" : "正在提取岗位要求（Mock）……");
      const report = await getJson("/reports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_document_id: job.id, mode: state.mode }),
        signal: controller.signal,
      });
      assertCurrent();
      detail = await getJson(`/reports/${report.id}`, { signal: controller.signal });
      assertCurrent();
    }
    state.jobDocumentId = job.id;
    state.jobReportId = detail.id;
    renderReview(detail);
    setStatus(roleBased ? "岗位样本画像已载入，请核对要求后继续。" : "岗位要求已提取，请确认或修改后继续。");
    $("#review").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    await cleanupUploadedDocuments(uploadedDocumentIds);
    if (epoch === state.selectionEpoch && error.name !== "AbortError") {
      setStatus(error.message || "分析失败，请检查服务日志。", true);
    }
  } finally {
    if (state.analysisController === controller) state.analysisController = null;
    button.disabled = false;
  }
});

$("#confirm-requirements").addEventListener("click", async () => {
  const button = $("#confirm-requirements");
  button.disabled = true;
  const epoch = state.selectionEpoch;
  const controller = new AbortController();
  state.analysisController = controller;
  const assertCurrent = () => {
    if (controller.signal.aborted || epoch !== state.selectionEpoch) {
      throw new DOMException("分析选择已更改，旧结果已丢弃。", "AbortError");
    }
  };
  try {
    if (!state.jobReportId || !state.jobDocumentId || !state.resumeDocumentId) {
      throw new Error("当前选择已过期，请重新上传材料并开始分析。");
    }
    const updated = await getJson(`/reports/${state.jobReportId}/requirements`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectReviewedRequirements()),
      signal: controller.signal,
    });
    assertCurrent();
    setStatus("岗位要求已确认，正在创建简历匹配任务……");
    const task = await getJson("/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        job_document_id: state.jobDocumentId,
        resume_document_id: state.resumeDocumentId,
        job_report_id: updated.id,
        mode: state.mode,
      }),
      signal: controller.signal,
    });
    assertCurrent();
    const completed = await waitForTask(task.id, { signal: controller.signal, epoch });
    const report = await getJson(`/gap-reports/${completed.result_gap_report_id}`, { signal: controller.signal });
    assertCurrent();
    $("#review").hidden = true;
    renderReport(report);
    await loadHistory();
    setStatus("分析完成。现在可以按四周计划开始补强。");
  } catch (error) {
    if (epoch === state.selectionEpoch && error.name !== "AbortError") {
      setStatus(error.message || "匹配失败，请检查服务日志。", true);
    }
  } finally {
    if (state.analysisController === controller) state.analysisController = null;
    button.disabled = false;
  }
});

$("#add-requirement").addEventListener("click", appendReviewRequirement);

$("#cancel-task").addEventListener("click", async () => {
  if (!state.currentTaskId) return;
  try {
    await getJson(`/tasks/${state.currentTaskId}/cancel`, { method: "POST" });
    $("#cancel-task").hidden = true;
    setStatus("已发送取消请求，任务会在当前阶段结束后停止。");
  } catch (error) {
    setStatus(error.message || "取消请求失败，请稍后重试。", true);
  }
});

$("#retry-task").addEventListener("click", async () => {
  if (!state.currentTaskId) return;
  try {
    await getJson(`/tasks/${state.currentTaskId}/retry`, { method: "POST" });
    const task = await waitForTask(state.currentTaskId);
    const report = await getJson(`/gap-reports/${task.result_gap_report_id}`);
    renderReport(report);
    await loadHistory();
  } catch (error) {
    setStatus(error.message || "任务失败。", true);
  }
});

$("#delete-report").addEventListener("click", async () => {
  if (!state.currentGapReportId || !window.confirm("确定删除这份分析报告吗？")) return;
  try {
    await getJson(`/gap-reports/${state.currentGapReportId}`, { method: "DELETE" });
    $("#result").hidden = true;
    state.currentGapReportId = null;
    await loadHistory();
    setStatus("分析报告已删除。");
  } catch (error) { setStatus(error.message, true); }
});

$("#delete-report-data").addEventListener("click", async () => {
  if (!state.currentGapReportId || !window.confirm("确定删除这份报告和未被其他分析或任务引用的源文件吗？任务历史会保留，此操作不可撤销。")) return;
  try {
    await getJson(`/gap-reports/${state.currentGapReportId}/data`, { method: "DELETE" });
    $("#result").hidden = true;
    state.currentGapReportId = null;
    await loadHistory();
    setStatus("报告和可清理的源数据已删除。共享源文件会被保留。");
  } catch (error) { setStatus(error.message, true); }
});

$("#refresh-history").addEventListener("click", () => loadHistory().catch((error) => setStatus(error.message, true)));
async function initializePage() {
  await loadAppConfig();
  try {
    await loadHistory();
  } catch {
    $("#history-list").innerHTML = '<p class="empty-state">暂时无法读取历史记录。</p>';
  }
  try {
    await restoreActiveTask();
  } catch (error) {
    setStatus(error.message || "暂时无法恢复任务状态。", true);
  }
}

initializePage();
