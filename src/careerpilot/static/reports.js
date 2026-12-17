(() => {
  const container = document.getElementById("report-list");
  const search = document.getElementById("report-search");
  const count = document.getElementById("report-count");
  let gapReports = [];
  let jobReports = [];

  const displayText = (value) => window.redactForDisplay ? window.redactForDisplay(value) : String(value ?? "");
  const escapeHtml = (value) => String(displayText(value)).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[character]);
  const dateText = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "时间未知" : new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"
    }).format(date);
  };
  const modeText = (mode) => mode === "live" ? "在线模型" : mode === "mock" ? "模拟模式" : "模式未知";
  const statusText = { supported: "有简历证据", partial: "证据不充分", missing: "暂缺少证据", unknown: "需要核对" };
  const importanceText = { must_have: "必要", preferred: "优先", unknown: "未标明" };
  const makeEmpty = (heading, message) => '<div class="ws-empty"><div><strong>' + escapeHtml(heading) + '</strong>' + escapeHtml(message) + '</div></div>';

  const gapDetailHtml = (report) => {
    const analysis = report.analysis;
    const items = (analysis.items || []).map((item) => (
      '<article class="ws-gap-item"><div class="ws-gap-heading"><strong>' + escapeHtml(item.requirement_name) +
        '</strong><span class="ws-gap-status">' + escapeHtml(statusText[item.status] || "需要核对") +
        '</span></div><small>' + escapeHtml(item.category) + ' · ' + escapeHtml(importanceText[item.importance] || "未标明") +
        '</small><p><b>岗位依据：</b>' + escapeHtml(item.requirement_quote) + '</p>' +
        '<p><b>简历证据：</b>' + escapeHtml(item.evidence_quote || "当前简历中未找到直接证据") + '</p>' +
        '<p><b>判断：</b>' + escapeHtml(item.assessment) + '</p><p><b>下一步：</b>' + escapeHtml(item.next_action) + '</p></article>'
    )).join("");
    const actions = (analysis.action_plan || []).map((action) => (
      '<article class="ws-action-item"><strong>第 ' + escapeHtml(action.week) + ' 周 · ' + escapeHtml(action.title) +
        '</strong><p>' + escapeHtml(action.goal) + '</p><small>交付物：' + escapeHtml(action.deliverable) +
        '；验收：' + escapeHtml(action.acceptance_criteria) + '</small></article>'
    )).join("");
    const roleSuggestions = (report.role_suggestions || []).map((item) => (
      '<article class="ws-gap-item"><div class="ws-gap-heading"><strong>' + escapeHtml(item.requirement_name) +
      '</strong><span class="ws-gap-status">' + escapeHtml(statusText[item.status] || item.status) + '</span></div>' +
      '<p><b>样本依据：</b>' + escapeHtml(item.sample_basis) + '</p>' +
      '<p><b>简历证据：</b>' + escapeHtml(item.resume_evidence) + '</p>' +
      '<p><b>建议位置：</b>' + escapeHtml(item.suggested_location) + '</p>' +
      '<p><b>优化建议：</b>' + escapeHtml(item.suggestion) + '</p>' +
      '<p><b>验证：</b>' + escapeHtml(item.verification) + '</p>' +
      (item.sources || []).map((source) => '<p><b>来源：</b><a href="' + escapeHtml(source.source_url) + '" target="_blank" rel="noreferrer">' +
        escapeHtml(source.company + ' · ' + source.title + ' · ' + (source.published_at || '日期未知')) + '</a>：' + escapeHtml(source.quote) + '</p>').join('') +
      '</article>'
    )).join('');
    return '<p class="ws-detail-summary">' + escapeHtml(analysis.summary) + '</p>' +
      (report.role_id ? '<p class="ws-detail-summary">岗位范围：实习。基于招聘样本的岗位参考，不代表某家公司的面试要求。有效样本：' + escapeHtml(report.profile_sample_count || 0) + ' 条、覆盖 ' + escapeHtml(report.profile_company_count || 0) + ' 家企业；画像版本 ' + escapeHtml(String(report.profile_version_id || '未知').slice(0, 8)) + '，更新于 ' + escapeHtml(report.profile_updated_at ? dateText(report.profile_updated_at) : '未知') + '；生成方式：' + escapeHtml(report.profile_generation_method || '规则聚合') + '。' + (report.profile_user_edited ? '岗位要求由用户在本报告中修改，不影响共享画像。' : '') + '</p>' : '') +
      '<h4 class="ws-detail-heading">能力证据对照</h4>' + (items || makeEmpty("暂无对照条目", "这份报告没有可展示的能力项。")) +
      (roleSuggestions ? '<h4 class="ws-detail-heading">优先简历优化建议（最多 3 项）</h4>' + roleSuggestions : '') +
      '<h4 class="ws-detail-heading">四周行动计划</h4>' + (actions || makeEmpty("暂无行动计划", "这份报告没有保存行动计划。"));
  };
  const requirementDetailHtml = (report) => {
    const analysis = report.analysis;
    const evidenceFor = (item) => (report.role_evidence || []).find((entry) => entry.is_requirement !== false &&
      entry.requirement_name === item.name && entry.source_quote === item.source_quote);
    const requirements = (analysis.requirements || []).map((item) => (
      '<article class="ws-gap-item"><div class="ws-gap-heading"><strong>' + escapeHtml(item.name) +
        '</strong><span class="ws-gap-status">' + escapeHtml(importanceText[item.importance] || "未标明") +
        '</span></div><small>' + escapeHtml(item.category) + (item.confidence == null ? '' : ' · 模型置信度 ' + Math.round(Number(item.confidence) * 100) + '%') +
        '</small><p>' + escapeHtml(item.description) + '</p><p><b>岗位原文：</b>' + escapeHtml(item.source_quote) + '</p>' +
        (evidenceFor(item) ? '<p><b>样本提及：</b>' + escapeHtml(evidenceFor(item).mention_job_count) + '/' + escapeHtml(evidenceFor(item).sample_count) + ' 条职位，覆盖 ' + escapeHtml(evidenceFor(item).company_count) + ' 家企业；明确要求 ' + escapeHtml(evidenceFor(item).required_job_count) + ' 条、优先项 ' + escapeHtml(evidenceFor(item).preferred_job_count) + ' 条、明确可选 ' + escapeHtml(evidenceFor(item).optional_job_count) + ' 条、任选其一组合 ' + escapeHtml(evidenceFor(item).alternative_job_count) + ' 条。频率只表示样本提及，不代表统一要求。</p>' +
          evidenceFor(item).evidence.filter((source) => source.kind !== 'company_intro').slice(0, 3).map((source) => '<p><b>来源：</b><a href="' + escapeHtml(source.source_url) + '" target="_blank" rel="noreferrer">' + escapeHtml(source.company + ' · ' + source.title + ' · ' + (source.published_at || '日期未知')) + '</a>：' + escapeHtml(source.quote) + '</p>').join('') : '') +
        '</article>'
    )).join("");
    const companyOnly = (report.role_evidence || []).filter((item) => item.is_requirement === false).map((item) => (
      '<article class="ws-gap-item"><strong>' + escapeHtml(item.requirement_name) + '</strong><small>仅在公司介绍中出现，不计入岗位要求频率</small>' +
      item.evidence.filter((source) => source.kind === 'company_intro').slice(0, 2).map((source) => '<p><a href="' + escapeHtml(source.source_url) + '" target="_blank" rel="noreferrer">' + escapeHtml(source.company + ' · ' + source.title) + '</a>：' + escapeHtml(source.quote) + '</p>').join('') + '</article>'
    )).join('');
    const missing = (analysis.missing_information || []).map((item) => '<li>' + escapeHtml(item) + '</li>').join("");
    return '<p class="ws-detail-summary">' + escapeHtml(analysis.summary) + '</p>' +
      '<h4 class="ws-detail-heading">提取出的岗位要求</h4>' + (requirements || makeEmpty("暂无岗位要求", "这条记录没有要求条目。")) +
      (report.profile_version_id ? '<p class="ws-detail-summary">基于招聘样本的岗位参考，不代表某家公司的面试要求。技能频率不代表录取概率、模型置信度或统一硬性要求。</p>' + (companyOnly ? '<h4 class="ws-detail-heading">仅公司介绍中出现</h4>' + companyOnly : '') : '') +
      (missing ? '<h4 class="ws-detail-heading">原文中需要补充的信息</h4><ul class="ws-missing-list">' + missing + '</ul>' : "");
  };
  const renderGapCard = (report) => (
    '<article class="ws-report-card" id="gap-' + escapeHtml(report.id) + '">' +
      '<div class="ws-report-card-head"><div><h3>' + escapeHtml(report.role_title) + '</h3><small class="ws-report-meta">' +
        escapeHtml(dateText(report.created_at)) + ' · ' + escapeHtml(report.item_count) + ' 项能力对照 · ' +
        escapeHtml(modeText(report.mode)) + (report.model_name ? ' · ' + escapeHtml(report.model_name) : "") + (report.role_id ? ' · 招聘样本画像' : "") +
        '</small></div><span class="ws-report-type">能力差距报告</span></div>' +
      '<p>' + escapeHtml(report.summary) + '</p>' +
      '<div class="ws-report-actions"><a class="primary-link" href="/gap-reports/' + encodeURIComponent(report.id) +
        '/export">导出 Markdown</a><button type="button" data-delete-gap="' + escapeHtml(report.id) +
        '">删除报告</button></div>' +
      '<details class="ws-report-details" data-gap-detail="' + escapeHtml(report.id) + '">' +
        '<summary>查看能力证据与行动计划</summary><div class="ws-detail-body">展开后读取报告详情…</div></details></article>'
  );
  const renderJobCard = (report) => (
    '<article class="ws-report-card" id="job-' + escapeHtml(report.id) + '">' +
      '<div class="ws-report-card-head"><div><h3>' + escapeHtml(report.role_title) + '</h3><small class="ws-report-meta">' +
        escapeHtml(dateText(report.created_at)) + ' · ' + escapeHtml(report.requirement_count) + ' 项岗位要求 · ' +
        escapeHtml(modeText(report.mode)) + (report.model_name ? ' · ' + escapeHtml(report.model_name) : "") + (report.generation_method === 'role_rules_v1' ? ' · 规则聚合' : "") +
        '</small></div><span class="ws-report-type is-job">岗位要求记录</span></div>' +
      '<p>' + escapeHtml(report.summary) + '</p>' +
      '<details class="ws-report-details" data-job-detail="' + escapeHtml(report.id) + '">' +
        '<summary>查看提取依据</summary><div class="ws-detail-body">展开后读取岗位要求…</div></details></article>'
  );
  const render = () => {
    const query = search.value.trim().toLocaleLowerCase();
    const gaps = gapReports.filter((item) => displayText(item.role_title + " " + item.summary).toLocaleLowerCase().includes(query));
    const jobs = jobReports.filter((item) => displayText(item.role_title + " " + item.summary).toLocaleLowerCase().includes(query));
    count.textContent = "共 " + (gaps.length + jobs.length) + " 条记录";
    if (!gaps.length && !jobs.length) {
      container.innerHTML = makeEmpty(gapReports.length || jobReports.length ? "没有匹配的报告" : "还没有分析报告",
        gapReports.length || jobReports.length ? "试试其他岗位名称或关键词。" : "完成一次岗位要求提取或简历能力分析后，报告会保存在这里。");
      return;
    }
    container.innerHTML =
      (gaps.length ? '<section class="ws-report-section"><h2 class="ws-report-section-title">能力差距报告 <span>' + gaps.length +
        '</span></h2>' + gaps.map(renderGapCard).join("") + '</section>' : "") +
      (jobs.length ? '<section class="ws-report-section"><h2 class="ws-report-section-title">岗位要求提取记录 <span>' + jobs.length +
        '</span></h2>' + jobs.map(renderJobCard).join("") + '</section>' : "");
    container.querySelectorAll("[data-gap-detail]").forEach((details) => {
      details.addEventListener("toggle", () => loadDetail(details, "/gap-reports/" + encodeURIComponent(details.dataset.gapDetail), gapDetailHtml));
    });
    container.querySelectorAll("[data-job-detail]").forEach((details) => {
      details.addEventListener("toggle", () => loadDetail(details, "/reports/" + encodeURIComponent(details.dataset.jobDetail), requirementDetailHtml));
    });
  };
  const loadDetail = async (details, path, renderDetail) => {
    if (!details.open || details.dataset.loaded === "true") return;
    const body = details.querySelector(".ws-detail-body");
    try {
      const response = await fetch(path, { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("读取详情失败 (" + response.status + ")");
      const result = await response.json();
      body.innerHTML = renderDetail(result);
      details.dataset.loaded = "true";
    } catch (error) {
      body.textContent = error.message;
    }
  };
  const load = async () => {
    try {
      const responses = await Promise.all([
        fetch("/gap-reports", { headers: { Accept: "application/json" } }),
        fetch("/reports", { headers: { Accept: "application/json" } })
      ]);
      if (responses.some((response) => !response.ok)) throw new Error("请求失败，请刷新页面后重试。");
      [gapReports, jobReports] = await Promise.all(responses.map((response) => response.json()));
      gapReports.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
      jobReports.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
      render();
      if (window.location.hash) {
        const target = document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
        if (target) target.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    } catch (error) {
      count.textContent = "读取失败";
      container.innerHTML = makeEmpty("暂时无法读取报告", error.message);
    }
  };
  search.addEventListener("input", render);
  container.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-delete-gap]");
    if (!button) return;
    const report = gapReports.find((item) => item.id === button.dataset.deleteGap);
    if (!report || !window.confirm("确定删除“" + displayText(report.role_title) + "”这份能力差距报告？其来源文件会保留。")) return;
    button.disabled = true;
    try {
      const response = await fetch("/gap-reports/" + encodeURIComponent(report.id), { method: "DELETE" });
      if (response.status === 409) throw new Error("该报告仍被分析任务引用，暂时不能删除。");
      if (!response.ok) throw new Error("删除失败 (" + response.status + ")");
      gapReports = gapReports.filter((item) => item.id !== report.id);
      render();
    } catch (error) {
      window.alert(error.message || "删除失败，请稍后重试。");
      button.disabled = false;
    }
  });
  load();
})();
