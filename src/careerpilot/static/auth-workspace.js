(() => {
  const name = document.getElementById("workspace-user");
  const logoutButton = document.getElementById("logout-button");
  if (!name || !logoutButton) return;

  fetch("/auth/status", { headers: { Accept: "application/json" } })
    .then(response => response.json())
    .then(status => {
      if (!status.authenticated) {
        window.location.replace("/login?next=" + encodeURIComponent(window.location.pathname + window.location.search));
        return;
      }
      name.textContent = "本地用户";
      name.removeAttribute("title");
    })
    .catch(() => {
      name.textContent = "本地账户";
    });

  logoutButton.addEventListener("click", async () => {
    logoutButton.disabled = true;
    logoutButton.textContent = "正在退出…";
    try {
      await fetch("/auth/logout", {
        method: "POST",
        headers: { Accept: "application/json" }
      });
    } finally {
      window.location.assign("/");
    }
  });
})();
