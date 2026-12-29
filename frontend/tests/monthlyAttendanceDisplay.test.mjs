import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { transformWithEsbuild } from "vite";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
const { createTheme, ThemeProvider } = createRequire(import.meta.url)("@mui/material/styles");

const page = new URL("../src/components/MonthlyAttendanceTable.jsx", import.meta.url);
const { code } = await transformWithEsbuild(await readFile(page, "utf8"), page.pathname, {
  jsx: "automatic", format: "cjs",
});
const mod = { exports: {} };
new Function("module", "require", code)(mod, createRequire(page));
for (const mode of ["dark", "light"]) {
  test("monthly display " + mode, () => {
    const report = {
      max_transits_in_month: 2,
      days: [
        { date: "1405/07/01", transits: ["06:05", "18:45"], previous_month: [true, false] },
        { date: "1405/07/02", transits: [], day_status: "leave",
          daily_absence: { kind: "leave", label: "غیبت", is_absence: true } },
        { date: "1405/07/03", transits: [], day_status: "leave",
          daily_absence: { kind: "leave", label: "استحقاقی", minutes: 393 } },
      ],
    };
    const html = renderToStaticMarkup(React.createElement(ThemeProvider,
      { theme: createTheme({ palette: { mode } }) }, React.createElement(mod.exports.default, { report })));
    assert.match(html, /aria-label="06:05، تردد ماه قبل"/);
    assert.equal(html.match(/<button/g)?.length, 1);
    assert.match(html, /استحقاقی \(6:33\)/);
    const rows = html.split("</tr>");
    assert.match(rows[2], /MuiChip-colorWarning/);
    assert.match(rows[3], /MuiChip-colorSuccess/);
  });
}
