// Takes the pictures for the README, of the page with its made-up data. Never of the real app: that would show what
// somebody has and watches. Run it with `just screenshots`, which also installs Playwright.
//
// To add one, give it a name and the steps from the address it starts at. `#` takes the options in src/mock/server.ts.
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";
import { createServer } from "vite";

const SIZE = { width: 1440, height: 900 };

const row = (page, name) => page.getByRole("row").filter({ hasText: name }).first();

const SHOTS = {
  films: { at: "/" },
  series: {
    at: "/?view=series",
    steps: async (page) => {
      await row(page, "Copper Valley").click();
      await page.locator("aside.panel .season-open").first().waitFor();
    },
  },
  delete: {
    at: "/",
    steps: async (page) => {
      await row(page, "Harbour Lights").click();
      await page.locator("aside.panel .danger-quiet").click();
      // It can only be pressed after the list has been on the screen for a moment
      await page.locator("dialog .dialog-foot .danger:enabled").waitFor();
    },
  },
};

const folder = process.argv[2] ?? "../docs/screenshots";
await mkdir(folder, { recursive: true });

process.env.VITE_MOCK = "1";
const server = await createServer({ server: { host: "127.0.0.1" }, logLevel: "warn" });
let browser;
try {
  await server.listen();
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  for (const [name, { at, steps }] of Object.entries(SHOTS)) {
    for (const colorScheme of ["light", "dark"]) {
      // A new one each time, so that no picture depends on those before it
      const context = await browser.newContext({
        viewport: SIZE,
        deviceScaleFactor: 2,
        colorScheme,
        reducedMotion: "reduce",
        locale: "en-GB",
        timezoneId: "UTC",
      });
      const page = await context.newPage();
      // The data has dates relative to now. Without this, every picture would be new each time
      await page.clock.setFixedTime(new Date("2027-01-01T12:00:00Z"));
      await page.goto(new URL(at, server.resolvedUrls.local[0]).href);
      // The system font in Playwright's image is a Chinese one without bold
      await page.addStyleTag({
        content: ':root { font-family: "Liberation Sans", sans-serif; --mono: "Liberation Mono", monospace; }',
      });
      // History has a list instead of a table
      await page.locator('[role="row"], .history li').filter({ hasText: "GB" }).first().waitFor();
      await page.getByRole("button", { name: "Don't show this again" }).click();
      await steps?.(page);
      // Otherwise a tooltip or a marked row can be in the picture
      await page.mouse.move(0, 0);
      await page.evaluate(() => document.fonts.ready);
      const path = `${folder}/${name}-${colorScheme}.png`;
      await page.screenshot({ path, animations: "disabled", caret: "hide" });
      console.log(path);
      await context.close();
    }
  }
} finally {
  await browser?.close();
  await server.close();
}
