// @ts-check
/** Small shared helpers used across the UI modules: a strict query selector,
 *  HTML escaping for text we drop into innerHTML, error-string trimming, and
 *  the opt-in debug flag. */

/** Opt-in tracing: `localStorage.setItem("s2s.debug", "1")` then reload. */
export const DEBUG = (() => {
  try {
    return localStorage.getItem("s2s.debug") === "1";
  } catch {
    return false;
  }
})();

/**
 * Query a single element, throwing if it's missing (so a broken selector fails
 * loudly at startup rather than as a later null-deref).
 * @template {HTMLElement} T
 * @param {string} selector
 * @returns {T}
 */
export function $(selector) {
  const el = document.querySelector(selector);
  if (!el) throw new Error(`Missing element: ${selector}`);
  return /** @type {T} */ (el);
}

/** @param {string} s @returns {string} */
export function escHtml(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/**
 * Inline markdown on an ALREADY HTML-escaped string. Only emits a fixed set of
 * safe tags (code/a/strong/em/del); link hrefs are restricted to http(s)/mailto,
 * so model text can never inject markup or a javascript: URL.
 * @param {string} s @returns {string}
 */
function mdInline(s) {
  return s
    .replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`)
    .replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+|mailto:[^\s)]+)\)/g,
      (_, t, u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${t}</a>`,
    )
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/__([^_]+)__/g, "<strong>$1</strong>")
    .replace(/~~([^~]+)~~/g, "<del>$1</del>")
    .replace(/(^|[^*])\*(?!\s)([^*\n]+?)\*(?!\*)/g, "$1<em>$2</em>")
    .replace(/(^|[^_\w])_(?!\s)([^_\n]+?)_(?![_\w])/g, "$1<em>$2</em>");
}

/**
 * Minimal, XSS-safe Markdown -> HTML for chat messages. The source is HTML-escaped
 * FIRST, then a whitelist of block (headings, ordered/unordered lists) and inline
 * markdown is applied, so only known-safe tags are ever produced.
 * @param {string} src @returns {string}
 */
export function mdToHtml(src) {
  if (!src) return "";
  // Some models emit a "numbered list" inline in one paragraph, no line breaks
  // ("...done.2.**Next:**..."). Put each inline marker on its own line so it
  // renders as a real list. Only fires when the marker follows sentence/clause
  // punctuation (how these models glue them) and is followed by ** or a letter —
  // so decimals ("3.14"), versions ("2.0") and ordinals in prose ("at 3. We…",
  // "I have 2. apples") are left alone.
  const normalized = src.replace(/([.:;)!?])[ \t]*(\d{1,2}[.)])(?=[ \t]*(?:\*\*|\p{L}))/gu, "$1\n$2 ");
  const lines = escHtml(normalized).replace(/\r\n/g, "\n").split("\n");
  /** @type {string[]} */
  const out = [];
  /** @type {"ul"|"ol"|null} */
  let list = null;
  const closeList = () => {
    if (list) {
      out.push(`</${list}>`);
      list = null;
    }
  };
  for (const line of lines) {
    const ol = line.match(/^\s{0,3}(\d{1,9})[.)]\s+(.*)$/);
    const ul = line.match(/^\s{0,3}[-*+]\s+(.*)$/);
    const h = line.match(/^\s{0,3}(#{1,6})\s+(.*)$/);
    if (ol) {
      if (list !== "ol") {
        closeList();
        out.push("<ol>");
        list = "ol";
      }
      out.push(`<li>${mdInline(ol[2])}</li>`);
    } else if (ul) {
      if (list !== "ul") {
        closeList();
        out.push("<ul>");
        list = "ul";
      }
      out.push(`<li>${mdInline(ul[1])}</li>`);
    } else if (h) {
      closeList();
      out.push(`<div class="md-h">${mdInline(h[2])}</div>`);
    } else if (!line.trim()) {
      closeList();
      out.push("<br>");
    } else {
      closeList();
      out.push(`<div>${mdInline(line)}</div>`);
    }
  }
  closeList();
  return out.join("");
}

/** Trim a long error message to fit the orb caption. @param {string} text */
export function truncateError(text) {
  if (text.length <= 90) return text;
  return text.slice(0, 87) + "…";
}
