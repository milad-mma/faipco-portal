// The API measures offsets in Unicode code points. Array.from preserves emoji.
export default function FeedbackText({ text, marks }) {
  if (!text || !marks?.length) return text ?? null;
  const chars = Array.from(text);
  const fragments = [];
  let cursor = 0;
  for (const [start, end] of marks) {
    if (start < cursor || end <= start || end > chars.length) continue;
    fragments.push(chars.slice(cursor, start).join(""));
    fragments.push(
      <span
        key={start}
        style={{
          textDecorationLine: "underline",
          textDecorationColor: "#ed202d",
          textDecorationThickness: "2px",
          textUnderlineOffset: "0.24em",
          textDecorationSkipInk: "none",
        }}
      >
        {chars.slice(start, end).join("")}
      </span>,
    );
    cursor = end;
  }
  fragments.push(chars.slice(cursor).join(""));
  return <>{fragments}</>;
}
