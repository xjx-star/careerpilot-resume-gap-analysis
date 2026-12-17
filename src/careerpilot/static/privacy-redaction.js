(() => {
  const nameParts = [0x4ee3, 0x5b87, 0x9e4f].map((codepoint) => String.fromCharCode(codepoint));
  const separator = "[\\s\\u200b\\u200c\\u200d·._-]*";
  const chineseName = new RegExp(nameParts.join(separator), "gi");
  const pinyinName = /\bdai[\s._-]*yu[\s._-]*peng\d*\b|\bdai[\s._-]*yupeng\d*\b/gi;
  const emailPattern = /\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/gi;
  const emailCheck = /\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i;
  const mobilePattern = /(^|[^\d])(1[3-9]\d{9})(?!\d)/g;
  const mobileCheck = /(^|[^\d])1[3-9]\d{9}(?!\d)/;
  const profilePattern = /\b(?:https?:\/\/)?(?:www\.)?(?:github\.com|gitlab\.com|gitee\.com)\/[A-Z0-9_.-]+\/?/gi;
  const redact = (value) => {
    let result = String(value ?? "");
    const containsContact = emailCheck.test(result) || mobileCheck.test(result);
    result = result
      .replace(emailPattern, "邮箱已隐藏")
      .replace(mobilePattern, (match, prefix) => prefix + "手机号已隐藏")
      .replace(chineseName, "已隐藏")
      .replace(pinyinName, "已隐藏");
    if (containsContact) result = result.replace(profilePattern, "个人主页已隐藏");
    return result;
  };
  window.redactForDisplay = redact;

  const displayAttributes = ["title", "alt", "aria-label", "placeholder"];
  const cleanNode = (node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      if (node.parentElement?.tagName === "SCRIPT" || node.parentElement?.tagName === "STYLE") return;
      const cleaned = redact(node.nodeValue);
      if (cleaned !== node.nodeValue) node.nodeValue = cleaned;
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE && node.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) return;
    if (node.nodeType === Node.ELEMENT_NODE) {
      if (node.tagName === "SCRIPT" || node.tagName === "STYLE") return;
      displayAttributes.forEach((attribute) => {
        const value = node.getAttribute(attribute);
        if (value === null) return;
        const cleaned = redact(value);
        if (cleaned !== value) node.setAttribute(attribute, cleaned);
      });
    }
    node.childNodes.forEach(cleanNode);
  };

  if (document.documentElement) {
    cleanNode(document.documentElement);
    const observer = new MutationObserver((mutations) => {
      mutations.forEach((mutation) => {
        if (mutation.type === "characterData") cleanNode(mutation.target);
        if (mutation.type === "childList") mutation.addedNodes.forEach(cleanNode);
        if (mutation.type === "attributes") cleanNode(mutation.target);
      });
    });
    observer.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: displayAttributes
    });
  }
})();
