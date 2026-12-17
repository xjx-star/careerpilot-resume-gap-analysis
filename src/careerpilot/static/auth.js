(() => {
  const page = document.body.dataset.authPage;
  const nextFromQuery = new URLSearchParams(window.location.search).get("next");

  function safeNextPath() {
    if (!nextFromQuery || !nextFromQuery.startsWith("/") || nextFromQuery.startsWith("//")) return "/workspace";
    try {
      const resolved = new URL(nextFromQuery, window.location.origin);
      return resolved.origin === window.location.origin ? resolved.pathname + resolved.search + resolved.hash : "/workspace";
    } catch {
      return "/workspace";
    }
  }

  async function readJson(response) {
    try { return await response.json(); } catch { return {}; }
  }

  function readableError(body, fallback) {
    const message = Array.isArray(body.detail)
      ? body.detail.map(item => item.msg || "请检查输入内容").join("；")
      : typeof body.detail === "string" ? body.detail : fallback;
    return window.redactForDisplay ? window.redactForDisplay(message) : message;
  }

  async function getStatus() {
    const response = await fetch("/auth/status", { headers: { Accept: "application/json" } });
    return response.ok ? response.json() : { setup_required: false, authenticated: false };
  }

  function showPasswordButtons() {
    document.querySelectorAll("[data-password-toggle]").forEach(button => {
      button.addEventListener("click", () => {
        const input = document.getElementById(button.dataset.passwordToggle);
        if (!input) return;
        const reveal = input.type === "password";
        input.type = reveal ? "text" : "password";
        button.textContent = reveal ? "隐藏" : "显示";
        button.setAttribute("aria-label", reveal ? "隐藏密码" : "显示密码");
      });
    });
  }

  async function initLanding() {
    const primary = document.getElementById("primary-cta");
    const secondary = document.getElementById("secondary-cta");
    const statusLine = document.getElementById("landing-status");
    try {
      const status = await getStatus();
      if (status.authenticated) {
        primary.href = "/workspace";
        primary.innerHTML = '进入工作台 <span class="auth-button-arrow" aria-hidden="true">↗</span>';
        secondary.href = "/workspace";
        secondary.textContent = "继续上次的分析";
        statusLine.textContent = "欢迎回来，你的本地工作台已准备好。";
      } else {
        primary.href = "/register";
        primary.innerHTML = '创建账号 <span class="auth-button-arrow" aria-hidden="true">↗</span>';
        secondary.href = "/login";
        secondary.textContent = "已有账号，登录";
        statusLine.textContent = "可以注册新账号或登录已有账号，继续整理岗位要求、简历证据和行动计划。";
      }
    } catch {
      statusLine.textContent = "暂时无法读取本地服务状态，请稍后刷新页面。";
    }
  }

  async function initLogin() {
    const form = document.getElementById("login-form");
    const errorLine = document.getElementById("auth-error");
    const submit = document.getElementById("login-submit");
    if (!form) return;
    const status = await getStatus();
    if (status.authenticated) {
      window.location.replace(safeNextPath());
      return;
    }
    if (status.setup_required) {
      window.location.replace("/register" + (nextFromQuery ? "?next=" + encodeURIComponent(nextFromQuery) : ""));
      return;
    }
    form.addEventListener("submit", async event => {
      event.preventDefault();
      errorLine.textContent = "";
      submit.disabled = true;
      submit.textContent = "正在登录…";
      const payload = {
        identifier: form.elements.identifier.value.trim(),
        password: form.elements.password.value
      };
      try {
        const response = await fetch("/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(payload)
        });
        const body = await readJson(response);
        if (!response.ok) {
          errorLine.textContent = readableError(body, "登录失败，请检查账号信息后重试。");
          return;
        }
        window.location.assign(safeNextPath());
      } catch {
        errorLine.textContent = "无法连接本地服务，请确认项目仍在运行。";
      } finally {
        submit.disabled = false;
        submit.textContent = "登录并进入工作台";
      }
    });
  }

  async function initRegister() {
    const form = document.getElementById("register-form");
    const errorLine = document.getElementById("auth-error");
    const submit = document.getElementById("register-submit");
    if (!form) return;
    const status = await getStatus();
    if (status.authenticated) {
      window.location.replace(safeNextPath());
      return;
    }
    form.addEventListener("submit", async event => {
      event.preventDefault();
      errorLine.textContent = "";
      const values = new FormData(form);
      if (values.get("password") !== values.get("password_confirm")) {
        errorLine.textContent = "两次输入的密码不一致。";
        return;
      }
      if (!document.getElementById("privacy-confirm").checked) {
        errorLine.textContent = "请先确认本地数据与隐私说明。";
        return;
      }
      submit.disabled = true;
      submit.textContent = "正在创建账号…";
      const payload = {
        username: values.get("username").trim(),
        email: values.get("email").trim(),
        password: values.get("password"),
        password_confirm: values.get("password_confirm")
      };
      try {
        const response = await fetch("/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(payload)
        });
        const body = await readJson(response);
        if (!response.ok) {
          errorLine.textContent = readableError(body, "账号创建失败，请检查输入内容。");
          return;
        }
        window.location.assign(safeNextPath());
      } catch {
        errorLine.textContent = "无法连接本地服务，请确认项目仍在运行。";
      } finally {
        submit.disabled = false;
        submit.textContent = "创建账号并进入";
      }
    });
  }

  function initForgotPassword() {
    const form = document.getElementById("reset-demo-form");
    const steps = document.getElementById("reset-demo-steps");
    const statusLine = document.getElementById("reset-demo-status");
    if (!form) return;
    form.addEventListener("submit", event => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      steps.hidden = false;
      statusLine.textContent = "流程演示完成：当前未接入邮件验证码服务，没有发送邮件，也没有修改账号密码。";
      statusLine.className = "auth-success";
    });
  }

  showPasswordButtons();
  if (page === "landing") initLanding();
  if (page === "login") initLogin();
  if (page === "register") initRegister();
  if (page === "forgot-password") initForgotPassword();
})();
