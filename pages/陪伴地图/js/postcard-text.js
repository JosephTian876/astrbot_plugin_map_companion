/** Shared type measurements for the printed album and the two-sided card. */
const segmenter = typeof Intl.Segmenter === "function" ? new Intl.Segmenter("zh", { granularity: "grapheme" }) : null;
export function graphemes(value) {
  const text = String(value ?? "");
  return segmenter ? Array.from(segmenter.segment(text), part => part.segment) : [...text];
}

export function sliceCodePoints(text, count) {
  return graphemes(text).slice(0, count).join("");
}

export function albumDate(value) {
  const match = /^(\d{4}-\d\d-\d\d)(?:[T ]([01]\d|2[0-3]):([0-5]\d)|$)/.exec(String(value ?? "").trim());
  if (match) {
    const date = new Date(match[1]);
    if (Number.isFinite(date.getTime()) && date.toISOString().startsWith(match[1])) {
      return { dayKey: match[1], stampDate: match[1].replaceAll("-", "."), timeShort: match[2] ? match[2] + ":" + match[3] : "" };
    }
  }
  return { dayKey: "日期未记录", stampDate: "日期未记录", timeShort: "" };
}

export function wrapCanvasLines(ctx, text, maxWidth, maxLines = 4) {
  if (maxWidth <= 0 || maxLines < 1) return [];
  const chars = graphemes(String(text ?? "").replace(/\r\n?/g, "\n"));
  const width = line => ctx?.measureText?.(line)?.width ?? graphemes(line).length * 24;
  const lines = [];
  let current = "";
  for (const ch of chars) {
    if (ch !== "\n" && width(current + ch) <= maxWidth) {
      current += ch;
      continue;
    }
    if (lines.length === maxLines - 1 || (!current && ch !== "\n" && width(ch) > maxWidth)) {
      const tail = graphemes(current);
      while (tail.length && width(tail.join("") + "…") > maxWidth) tail.pop();
      if (width("…") <= maxWidth) lines.push(tail.join("") + "…");
      return lines;
    }
    lines.push(current);
    current = ch === "\n" ? "" : ch;
  }
  if (current) lines.push(current);
  return lines;
}

export function fittedText(ctx, text, width) {
  return wrapCanvasLines(ctx, text, width, 1)[0] || "";
}
