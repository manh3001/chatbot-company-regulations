const test = require("node:test");
const assert = require("node:assert/strict");
const { escapeHtml, renderMarkdown, parseSSE } = require("../../static/lib.js");

test("escapeHtml neutralizes HTML", () => {
  assert.equal(
    escapeHtml('<script>"x"&\'</script>'),
    "&lt;script&gt;&quot;x&quot;&amp;&#39;&lt;/script&gt;"
  );
});

test("renderMarkdown escapes before transforming", () => {
  const html = renderMarkdown("<b>hi</b>");
  assert.ok(html.includes("&lt;b&gt;hi&lt;/b&gt;"));
  assert.ok(!html.includes("<b>hi</b>"));
});

test("renderMarkdown handles bold, italic, and inline code", () => {
  assert.ok(renderMarkdown("**bold**").includes("<strong>bold</strong>"));
  assert.ok(renderMarkdown("*it*").includes("<em>it</em>"));
  assert.ok(renderMarkdown("`code`").includes("<code>code</code>"));
});

test("renderMarkdown builds an unordered list", () => {
  const html = renderMarkdown("- a\n- b");
  assert.ok(html.includes("<ul>"));
  assert.equal((html.match(/<li>/g) || []).length, 2);
  assert.ok(html.includes("</ul>"));
});

test("renderMarkdown builds an ordered list", () => {
  const html = renderMarkdown("1. a\n2. b");
  assert.ok(html.includes("<ol>"));
  assert.ok(html.includes("</ol>"));
});

test("renderMarkdown renders headings", () => {
  assert.ok(renderMarkdown("## Title").includes("<h2>Title</h2>"));
});

test("parseSSE returns complete frames and keeps the remainder", () => {
  const { events, rest } = parseSSE(
    'data: {"text":"a"}\n\nevent: meta\ndata: {"x":1}\n\ndata: {"text":"b"}'
  );
  assert.equal(events.length, 2);
  assert.equal(events[0].event, "message");
  assert.equal(events[0].data, '{"text":"a"}');
  assert.equal(events[1].event, "meta");
  assert.equal(rest, 'data: {"text":"b"}');
});

test("parseSSE completes a split frame across two calls", () => {
  const first = parseSSE('data: {"text":"a"}\n\nev');
  assert.equal(first.events.length, 1);
  assert.equal(first.rest, "ev");
  const second = parseSSE(first.rest + "ent: meta\ndata: {}\n\n");
  assert.equal(second.events.length, 1);
  assert.equal(second.events[0].event, "meta");
  assert.equal(second.rest, "");
});
