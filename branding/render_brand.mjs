/** Rebuild Catfish's vector identity and platform assets from one geometry. */
import fs from 'node:fs/promises';
import path from 'node:path';
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(here);
const require = createRequire(import.meta.url);
// Pass SHARP_MODULE when Sharp is supplied by an external build environment.
const sharp = require(process.env.SHARP_MODULE || 'sharp');
const app = path.join(root, 'edge/companion-app');
const release = path.join(here, 'releases/original-evolution');
const icons = path.join(app, 'src-tauri/icons');
const colors = { teal: '#0A464C', cream: '#FAF1E4', soft: '#8DB5B0', orange: '#F47B3D' };
const top = 'M 181 86 C 149 64 113 65 86 88 C 59 111 57 143 73 163';
const bottom = 'M 181 171 C 148 191 109 185 84 160 C 58 134 56 104 74 83';
const curve = (d, color, width = 15) => `<path d="${d}" fill="none" stroke="${color}" stroke-width="${width}" stroke-linecap="round"/>`;
function symbol() {
  return `${curve(bottom, colors.soft)}
    ${curve(top, colors.cream)}
    <circle cx="73" cy="163" r="12" fill="${colors.orange}"/>
    <circle cx="180" cy="128" r="15" fill="${colors.cream}"/>
    <circle cx="183" cy="127" r="7.5" fill="${colors.teal}"/>
    <circle cx="186" cy="123" r="2.5" fill="${colors.cream}"/>`;
}
function svg(body, title = 'Catfish', size = 256) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="${size}" height="${size}" role="img" aria-label="${title}"><title>${title}</title>${body}</svg>\n`;
}
const circle = `<circle cx="128" cy="128" r="120" fill="${colors.teal}"/>`;
const tile = `<rect width="256" height="256" rx="57" fill="${colors.teal}"/>`;
const full = `<rect width="256" height="256" fill="${colors.teal}"/>`;
// A transparent monochrome eye uses a mask rather than a painted background.
function monoSymbol(ink) {
  return `<defs><mask id="eye"><rect width="256" height="256" fill="white"/><circle cx="183" cy="127" r="7.5" fill="black"/></mask><mask id="overlap"><rect width="256" height="256" fill="white"/>${curve(top, 'black', 23)}</mask></defs>
    <g mask="url(#eye)"><g mask="url(#overlap)">${curve(bottom, ink)}</g>${curve(top, ink)}<circle cx="73" cy="163" r="12" fill="${ink}"/><circle cx="180" cy="128" r="15" fill="${ink}"/></g>`;
}
await fs.mkdir(release, { recursive: true });
const masters = {
  'logo-mark.svg': svg(circle + symbol()),
  'logo-symbol.svg': svg(symbol()),
  'logo-symbol-dark.svg': svg(symbol().replaceAll(colors.cream, colors.teal).replace('r="7.5" fill="#0A464C"', 'r="7.5" fill="#FAF1E4"')),
  'logo-mark-mono.svg': svg(monoSymbol('currentColor')),
  'logo-mark-reverse.svg': svg(monoSymbol('#FFFFFF')),
  'app-icon-master.svg': svg(tile + symbol(), 'Catfish application icon', 1024),
  'app-icon-square.svg': svg(full + symbol(), 'Catfish mobile icon', 1024),
};
for (const [name, source] of Object.entries(masters)) await fs.writeFile(path.join(here, name), source);
for (const [source, target] of [
  ['logo-mark.svg', 'catfish-logo.svg'],
  ['avatar-circle.svg', 'catfish-avatar.svg'],
  ['logo-mascot.svg', 'catfish-mascot.svg'],
]) await fs.copyFile(path.join(here, source), path.join(app, 'public', target));
await fs.copyFile(path.join(here, 'logo-mascot.svg'), path.join(root, 'edge/mobile-app/public/catfish-mascot.svg'));
for (const name of [...Object.keys(masters), 'logo-mascot.svg', 'avatar-circle.svg', 'pet-mascot.svg']) {
  const input = path.join(here, name);
  await fs.copyFile(input, path.join(release, name));
  await sharp(input).resize(1200, 1200, { fit: 'contain', background: '#00000000' }).png().toFile(path.join(release, name.replace('.svg', '-1200.png')));
}
for (const name of ['logo-mark', 'logo-mascot']) await fs.copyFile(path.join(release, `${name}-1200.png`), path.join(here, `${name}-1200.png`));
const cli = path.join(app, 'node_modules/@tauri-apps/cli/tauri.js');
execFileSync(process.execPath, [cli, 'icon', path.join(here, 'app-icon-square.svg'), '-o', icons], { cwd: app, stdio: 'inherit' });
// macOS uses a rounded tile; iOS receives a full-bleed, opaque square.
const desktop = path.join(release, 'desktop');
execFileSync(process.execPath, [cli, 'icon', path.join(here, 'app-icon-master.svg'), '-o', desktop], { cwd: app, stdio: 'ignore' });
await fs.copyFile(path.join(desktop, 'icon.icns'), path.join(icons, 'icon.icns'));
const ios = path.join(icons, 'ios');
for (const name of await fs.readdir(ios)) {
  if (!name.endsWith('.png')) continue;
  const file = path.join(ios, name);
  const { width, height } = await sharp(file).metadata();
  const png = await sharp(path.join(here, 'app-icon-square.svg')).resize(width, height).flatten({ background: colors.teal }).png().toBuffer();
  await fs.writeFile(file, png);
}
await fs.copyFile(path.join(ios, 'AppIcon-512@2x.png'), path.join(root, 'edge/mobile-app/ios/App/App/Assets.xcassets/AppIcon.appiconset/AppIcon-512@2x.png'));
// Android adaptive icons: transparent symbol with safe space, separate teal background.
for (const [density, size] of Object.entries({ mdpi: 108, hdpi: 162, xhdpi: 216, xxhdpi: 324, xxxhdpi: 432 })) {
  const fg = svg(`<g transform="translate(42 42) scale(.672)">${symbol()}</g>`);
  await sharp(Buffer.from(fg)).resize(size, size).png().toFile(path.join(icons, `android/mipmap-${density}/ic_launcher_foreground.png`));
}
await fs.writeFile(path.join(icons, 'android/values/ic_launcher_background.xml'), `<resources><color name="ic_launcher_background">${colors.teal}</color></resources>\n`);
await fs.cp(icons, path.join(release, 'app-icons'), { recursive: true });
console.log('Catfish vectors, app resources, and release assets regenerated.');
