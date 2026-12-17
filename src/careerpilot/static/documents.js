(() => {
  const container = document.getElementById("document-list");
  const count = document.getElementById("document-count");
  const search = document.getElementById("document-search");
  const filterButtons = Array.from(document.querySelectorAll("[data-filter]"));
  const kinds = {
    job_description: ["岗位描述", "岗"],
    resume: ["简历", "简"],
    learning_note: ["学习资料", "学"],
    project_note: ["项目材料", "项"]
  };
  let documents = [];
  let activeKind = "all";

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
  const sizeText = (bytes) => {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  };
  const render = () => {
    const query = search.value.trim().toLocaleLowerCase();
    const visible = documents.filter((item) => (
      (activeKind === "all" || item.kind === activeKind) &&
      displayText(item.source_name).toLocaleLowerCase().includes(query)
    ));
    count.textContent = "共 " + visible.length + " 份";
    if (!visible.length) {
      container.innerHTML = '<div class="ws-empty"><div><strong>' +
        (documents.length ? "没有匹配的资料" : "文档库还是空的") + '</strong>' +
        (documents.length ? "试试其他名称或文档类型。" : "去开始分析，上传一份岗位描述或简历。") + '</div></div>';
      return;
    }
    container.innerHTML = visible.map((item) => {
      const kind = kinds[item.kind] || ["资料", "文"];
      return '<article class="ws-doc-row" data-kind="' + escapeHtml(item.kind) + '">' +
        '<span class="ws-doc-icon" aria-hidden="true">' + kind[1] + '</span>' +
        '<div class="ws-doc-title"><strong title="' + escapeHtml(item.source_name) + '">' + escapeHtml(item.source_name) +
          '</strong><small>保存于 ' + escapeHtml(dateText(item.created_at)) + '</small></div>' +
        '<span class="ws-doc-meta">' + escapeHtml(sizeText(item.size_bytes)) + ' · ' + escapeHtml(item.char_count) + ' 字</span>' +
        '<span class="ws-doc-kind">' + kind[0] + '</span>' +
        '<button class="ws-delete-button" type="button" data-delete-document="' + escapeHtml(item.id) +
          '" aria-label="删除 ' + escapeHtml(item.source_name) + '">删除</button></article>';
    }).join("");
  };
  const load = async () => {
    container.innerHTML = '<div class="ws-empty">正在读取本地文档…</div>';
    try {
      const response = await fetch("/documents", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(response.status === 401 ? "请先登录后查看文档。" : "请求失败 (" + response.status + ")");
      documents = await response.json();
      documents.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
      render();
    } catch (error) {
      count.textContent = "读取失败";
      container.innerHTML = '<div class="ws-empty"><div><strong>暂时无法读取文档</strong>' + escapeHtml(error.message) + '</div></div>';
    }
  };
  search.addEventListener("input", render);
  filterButtons.forEach((button) => button.addEventListener("click", () => {
    activeKind = button.dataset.filter;
    filterButtons.forEach((item) => item.classList.toggle("is-current", item === button));
    render();
  }));
  container.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-delete-document]");
    if (!button) return;
    const item = documents.find((entry) => entry.id === button.dataset.deleteDocument);
    if (!item || !window.confirm("确定删除“" + displayText(item.source_name) + "”？被分析报告引用的资料无法删除。")) return;
    button.disabled = true;
    try {
      const response = await fetch("/documents/" + encodeURIComponent(item.id), { method: "DELETE" });
      if (response.status === 409) throw new Error("这份文档已被报告或任务引用，暂时不能删除。");
      if (!response.ok) throw new Error("删除失败 (" + response.status + ")");
      documents = documents.filter((entry) => entry.id !== item.id);
      render();
    } catch (error) {
      window.alert(error.message);
      button.disabled = false;
    }
  });
  load();
})();
