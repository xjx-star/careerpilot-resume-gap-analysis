(() => {
  const $ = (selector) => document.querySelector(selector);
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  })[character]);
  const dateText = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "时间未知" : new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"
    }).format(date);
  };
  const requestJson = async (path) => {
    const response = await fetch(path, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("读取数据失败 (" + response.status + ")");
    return response.json();
  };
  const showEmpty = (container, heading, message) => {
    container.innerHTML = '<div class="ws-empty"><div><strong>' + escapeHtml(heading) + '</strong>' + escapeHtml(message) + '</div></div>';
  };

  const renderReports = (reports) => {
    const container = $("#recent-reports");
    if (!reports.length) {
      showEmpty(container, "还没有能力差距报告", "上传岗位描述与简历后，完成一次分析，报告就会显示在这里。");
      return;
    }
    container.innerHTML = reports.slice(0, 4).map((report) => (
      '<article class="ws-report-item">' +
        '<span class="ws-report-icon" aria-hidden="true">◈</span>' +
        '<div class="ws-report-main"><strong>' + escapeHtml(report.role_title) + '</strong>' +
          '<small>' + escapeHtml(dateText(report.created_at)) + ' · ' + escapeHtml(report.item_count) + ' 项能力对照 · ' +
          escapeHtml(report.mode === "live" ? "在线模型" : report.mode === "mock" ? "模拟模式" : "模式未知") + '</small></div>' +
        '<a href="/reports-view#gap-' + encodeURIComponent(report.id) + '">查看</a>' +
      '</article>'
    )).join("");
  };
  const taskLabel = (task) => {
    if (task.status === "succeeded") return ["已完成", ""];
    if (task.status === "failed") return ["失败", "is-error"];
    if (task.status === "cancelled") return ["已取消", "is-error"];
    return [task.status === "running" ? "进行中" : "排队中", "is-pending"];
  };
  const renderTasks = (tasks) => {
    const container = $("#recent-tasks");
    if (!tasks.length) {
      showEmpty(container, "暂时没有分析任务", "新建能力分析后，任务进度和结果会保存在本地。");
      return;
    }
    container.innerHTML = tasks.slice(0, 5).map((task) => {
      const state = taskLabel(task);
      return '<article class="ws-task-item"><div><strong>' + escapeHtml(task.current_step || "能力差距分析") +
        '</strong><small>' + escapeHtml(dateText(task.updated_at)) + ' · ' + escapeHtml(task.mode === "live" ? "在线模型" : "模拟模式") +
        (task.error_message ? ' · ' + escapeHtml(task.error_message) : "") + '</small></div>' +
        '<span class="ws-task-state ' + state[1] + '">' + state[0] + '</span></article>';
    }).join("");
  };

  Promise.all([
    requestJson("/auth/status"),
    requestJson("/documents"),
    requestJson("/reports"),
    requestJson("/gap-reports"),
    requestJson("/tasks")
  ]).then(([auth, documents, reports, gapReports, tasks]) => {
    if (!auth.authenticated) return;
    const username = "同学";
    $("#dashboard-name").textContent = username;
    const avatar = $("#workspace-avatar");
    if (avatar) avatar.textContent = Array.from(username)[0] || "C";
    $("#stat-documents").textContent = String(documents.length);
    $("#stat-reports").textContent = String(gapReports.length);
    $("#stat-tasks").textContent = String(tasks.filter((task) => ["queued", "running"].includes(task.status)).length);
    renderReports(gapReports.slice().sort((a, b) => new Date(b.created_at) - new Date(a.created_at)));
    renderTasks(tasks.slice().sort((a, b) => new Date(b.updated_at) - new Date(a.updated_at)));
  }).catch((error) => {
    showEmpty($("#recent-reports"), "暂时无法读取报告", error.message);
    showEmpty($("#recent-tasks"), "暂时无法读取任务", "刷新页面后重试。");
  });
})();
