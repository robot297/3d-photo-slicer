"""Local browser interface for the filament painter."""

import binascii
import io
import json
import threading
import uuid

from flask import Flask, jsonify, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

from .generation_service import analyze_logo_output, generate_output


MAX_REQUEST_BYTES = 28 * 1024 * 1024
DOWNLOADS = {}
DOWNLOADS_LOCK = threading.Lock()
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES


PAGE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Filament Painter</title>
  <style>
    :root { color-scheme: light; font: 16px/1.5 system-ui, sans-serif; color: #202a35; background: #f3f5f8; }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    body { margin: 0; }
    main { max-width: 980px; margin: 36px auto; padding: 0 20px; }
    h1 { margin-bottom: 4px; font-size: 2rem; }
    h2 { margin: 0 0 14px; font-size: 1.15rem; }
    .intro { margin-top: 0; color: #5b6673; }
    .card { margin: 18px 0; padding: 22px; background: white; border: 1px solid #dfe4ea; border-radius: 12px; }
    label { display: block; font-weight: 600; }
    input, button { font: inherit; }
    input[type="number"], input[type="text"], input[type="color"] { width: 100%; margin-top: 5px; padding: 8px; border: 1px solid #bdc6d0; border-radius: 6px; }
    input[type="color"] { height: 42px; padding: 3px; }
    input[type="file"] { display: block; max-width: 100%; margin-top: 8px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 14px; }
    .filament { display: grid; grid-template-columns: 1.2fr 72px 1fr auto; gap: 10px; align-items: end; margin: 10px 0; }
    .filament-td[hidden], .remove[hidden] { display: none; }
    button, .download { cursor: pointer; border: 0; border-radius: 7px; padding: 10px 15px; background: #1769aa; color: white; font-weight: 650; }
    button.secondary { background: #e8eef4; color: #23384b; }
    button.remove { padding: 9px 11px; background: #f4e8e8; color: #713737; }
    button:disabled { opacity: .55; cursor: wait; }
    .actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 18px; }
    #status { color: #596675; }
    #error { color: #a32121; white-space: pre-wrap; }
    #result { display: none; }
    #preview { display: block; max-width: 100%; max-height: 500px; margin: 0 auto; border: 1px solid #dfe4ea; }
    pre { overflow: auto; padding: 14px; background: #f3f5f8; border-radius: 7px; }
    .hint { margin: 7px 0 0; color: #677382; font-size: .9rem; }
    .choice { display: flex; flex-wrap: wrap; gap: 18px; }
    .choice label { font-weight: 500; }
    select { font: inherit; width: 100%; margin-top: 5px; padding: 8px; border: 1px solid #bdc6d0; border-radius: 6px; background: white; }
    .mapping-row, .slot-row { display: grid; grid-template-columns: 42px 1fr 1.4fr; gap: 12px; align-items: center; margin: 8px 0; }
    .slot-row { grid-template-columns: 1.6fr 90px; }
    .swatch { width: 42px; height: 32px; border: 1px solid #bdc6d0; border-radius: 6px; }
    .warning { color: #8a5300; }
    details { margin-top: 14px; }
    summary { cursor: pointer; font-weight: 600; }
    @media (max-width: 620px) { main { margin: 20px auto; } .card { padding: 16px; } .filament { grid-template-columns: 1fr 60px; } }
  </style>
</head>
<body>
<main>
  <h1>Filament Painter</h1>
  <p class="intro">Turn an image into a layered print, a color preview, and files for your slicer.</p>
  <form id="form">
    <section class="card">
      <h2>What are you making?</h2>
      <div class="choice" role="radiogroup">
        <label><input type="radio" name="output_type" value="image" checked> Image print</label>
        <label><input type="radio" name="output_type" value="light_box"> Light box (logo with LED strip)</label>
      </div>
    </section>
    <div id="image-form">
    <section class="card">
      <h2>1. Choose an image</h2>
      <label for="image">Photo or image</label>
      <input id="image" type="file" accept="image/*" required>
      <p class="hint">Image brightness controls the print height; color comes from the filament stack below.</p>
    </section>
    <section class="card">
      <h2>2. Print settings</h2>
      <div class="grid">
        <label>Width (mm)<input name="width" type="number" value="100" min="1" max="500" step="1"></label>
        <label>Resolution (mm/px)<input name="resolution" type="number" value="0.25" min="0.05" max="2" step="0.05"></label>
        <label>Layer height (mm)<input name="layer_height" type="number" value="0.08" min="0.01" max="1" step="0.01"></label>
        <label>Base height (mm)<input name="base" type="number" value="0.48" min="0.01" max="10" step="0.01"></label>
        <label>Max height (mm)<input name="max_height" type="number" value="2.4" min="0.02" max="20" step="0.01"></label>
      </div>
      <label style="margin-top:14px;font-weight:500"><input name="invert" type="checkbox"> Invert brightness (dark areas become tall)</label>
    </section>
    <section class="card">
      <h2>3. Color mode and filaments</h2>
      <label>Color mode
        <select id="color-mode" name="color_mode">
          <option value="tonal">Tonal stack (STL + layer swaps)</option>
          <option value="cmyk">Four-color image (multi-material 3MF)</option>
          <option value="h3c">H3C mixed-color image</option>
        </select>
      </label>
      <label id="h3c-color-setting" style="margin-top:14px" hidden>
        Maximum mixed colors: <output id="h3c-color-value" for="h3c-max-colors">64</output>
        <input id="h3c-max-colors" type="range" min="16" max="64" step="1" value="64">
      </label>
      <label id="rendering-setting" style="margin-top:14px" hidden>Color rendering
        <select id="color-rendering" name="color_rendering">
          <option value="dithered">Dithered (blends colors visually)</option>
          <option value="solid">No dithering (solid color regions)</option>
        </select>
      </label>
      <p id="stack-description" class="hint">List filaments in print order, bottom to top. Each higher filament starts at a swap layer.</p>
      <div id="filaments"></div>
      <div class="actions"><button id="add-filament" class="secondary" type="button">Add filament</button></div>
      <div id="swap-settings">
      <label style="margin-top:15px">Custom swap heights (mm, optional)
        <input id="swap-at" type="text" placeholder="Leave blank to distribute by transmission distance">
      </label>
      <p class="hint">Enter one height per filament after the first, separated by spaces or commas.</p>
      </div>
      <p id="cmyk-note" class="hint" hidden></p>
    </section>
    </div>
    <div id="light-box-form" hidden>
    <section class="card">
      <h2>1. Printer and colors</h2>
      <div class="grid">
        <label>Printer
          <select id="lb-printer">
            <option value="h3c">Bambu Lab H3C</option>
            <option value="p2s">Bambu Lab P2S with AMS</option>
          </select>
        </label>
        <label id="lb-ams-setting" hidden>AMS units
          <input id="lb-ams" type="number" value="1" min="1" max="4" step="1">
        </label>
        <label>Color method
          <select id="lb-method">
            <option value="direct">Direct: one filament per logo color</option>
            <option value="mixed">Mixed: H3C mixes from five base filaments</option>
          </select>
        </label>
      </div>
      <p id="lb-method-hint" class="hint"></p>
    </section>
    <section class="card">
      <h2>2. Logo</h2>
      <label for="lb-logo">PNG logo</label>
      <input id="lb-logo" type="file" accept="image/png">
      <p class="hint">Transparent areas become the opaque background. The logo's colors are detected after you choose a file.</p>
      <div id="lb-colors" hidden>
        <h2 style="margin-top:18px">Logo colors</h2>
        <p class="hint">Choose what each detected color prints with. Colors set to Background stay dark.</p>
        <div id="lb-mapping"></div>
        <p id="lb-merges" class="warning" hidden></p>
        <h2 style="margin-top:18px">Filament slots</h2>
        <p id="lb-slots-hint" class="hint"></p>
        <div id="lb-slots"></div>
      </div>
    </section>
    <section class="card">
      <h2>3. Box, strip, and face mount</h2>
      <div class="grid">
        <label>Box width (mm)<input id="lb-width" type="number" value="180" min="40" max="400" step="1"></label>
        <label>Wall thickness (mm)<input id="lb-wall" type="number" value="2.4" min="1.6" max="6" step="0.1"></label>
        <label>LED strip width
          <select id="lb-strip">
            <option value="8">8 mm</option>
            <option value="10" selected>10 mm</option>
            <option value="12">12 mm</option>
          </select>
        </label>
        <label>Face mount
          <select id="lb-mount">
            <option value="snap">Snap-in (spring tabs click into the walls)</option>
            <option value="ledge">Drop-in ledge (loose)</option>
            <option value="slide">Slide-in slot</option>
          </select>
        </label>
      </div>
      <details>
        <summary>Advanced</summary>
        <div class="grid" style="margin-top:10px">
          <label>Fit clearance (mm per side)<input id="lb-clearance" type="number" value="0.25" min="0.05" max="1" step="0.05"></label>
        </div>
      </details>
      <p class="hint">The strip is edge-lit: it runs along the inner walls, under a lip. The box height follows from the strip width and mount.</p>
    </section>
    </div>
    <section class="card">
      <div class="actions">
        <button id="generate" type="submit">Generate print files</button>
        <span id="status" role="status"></span>
      </div>
      <p id="error" role="alert"></p>
    </section>
  </form>
  <section id="result" class="card">
    <h2>Preview</h2>
    <img id="preview" alt="Estimated print color preview">
    <h2 id="details-heading" style="margin-top:20px">Filament changes</h2>
    <pre id="swaps"></pre>
    <div class="actions"><a id="download" class="download">Download print files (.zip)</a></div>
    <p id="result-hint" class="hint">Import the STL into Bambu Studio and set up AMS color changes using the swap list.</p>
  </section>
</main>
<script>
const defaults = [
  {name: "Black", color: "#111111", td: 0.6},
  {name: "Gray", color: "#808080", td: 1.5},
  {name: "White", color: "#F5F5F5", td: 2.5}
];
const multiColorDefaults = [
  {name: "Cyan", color: "#00FFFF", td: 1},
  {name: "Magenta", color: "#FF00FF", td: 1},
  {name: "Yellow", color: "#FFFF00", td: 1},
  {name: "Black", color: "#000000", td: 1}
];
const h3cDefaults = [
  {name: "White", color: "#FFFFFF", td: 1},
  {name: "Cyan", color: "#0090DA", td: 1},
  {name: "Magenta", color: "#E24585", td: 1},
  {name: "Yellow", color: "#FCE300", td: 1},
  {name: "Black", color: "#000000", td: 1}
];
const filamentList = document.querySelector("#filaments");
const errorBox = document.querySelector("#error");
const filamentSets = {tonal: defaults, cmyk: multiColorDefaults, h3c: h3cDefaults};
let downloadUrl = "";
let currentMode = "tonal";

function addFilament(filament = {name: "", color: "#2255CC", td: 1}) {
  const row = document.createElement("div");
  row.className = "filament";
  row.innerHTML = '<label>Name<input class="fil-name" type="text" maxlength="40" required></label>' +
    '<label>Color<input class="fil-color" type="color"></label>' +
    '<label class="filament-td">TD (mm)<input class="fil-td" type="number" min="0.01" max="100" step="0.01" required></label>' +
    '<button class="remove" type="button" aria-label="Remove filament">Remove</button>';
  row.querySelector(".fil-name").value = filament.name;
  row.querySelector(".fil-color").value = filament.color;
  row.querySelector(".fil-td").value = filament.td;
  row.querySelector(".remove").addEventListener("click", () => row.remove());
  filamentList.append(row);
}
function readFilaments() {
  return [...filamentList.querySelectorAll(".filament")].map(row => ({
    name: row.querySelector(".fil-name").value,
    color: row.querySelector(".fil-color").value,
    td: Number(row.querySelector(".fil-td").value)
  }));
}
function setFilaments(filaments) {
  filamentList.replaceChildren();
  filaments.forEach(addFilament);
}
function updateMode() {
  const mode = document.querySelector("#color-mode").value;
  const cmyk = mode === "cmyk";
  const h3c = mode === "h3c";
  const multiMaterial = cmyk || h3c;
  const rendering = document.querySelector("#color-rendering").value;
  document.querySelector("#h3c-color-setting").hidden = !h3c;
  document.querySelector("#stack-description").textContent = cmyk
    ? "Set the four filament colors you will assign to your printer's AMS slots."
    : h3c
      ? "Set the five physical H3C base colors in this order: White, Cyan, Magenta, Yellow, Black."
      : "List filaments in print order, bottom to top. Each higher filament starts at a swap layer.";
  document.querySelector("#rendering-setting").hidden = !cmyk;
  document.querySelector("#swap-settings").hidden = multiMaterial;
  document.querySelector("#cmyk-note").hidden = !multiMaterial;
  document.querySelector("#cmyk-note").textContent = h3c
    ? `H3C mixing can span a continuous color range. The image is quantized to up to ${document.querySelector("#h3c-max-colors").value} target colors; generated ratios are estimates and may need calibration.`
    : !cmyk ? "" : (rendering === "solid"
      ? "No dithering: every area uses one nearest filament color. Gradients and colors between your four spools will appear as larger solid regions. This is not ink-style CMYK mixing, and without white filament light colors are limited."
      : "Dithering blends colors visually using small regions of your four filament colors. This is not ink-style CMYK mixing, and without white filament light colors are limited.");
  document.querySelector("#add-filament").hidden = multiMaterial;
  filamentList.querySelectorAll(".filament").forEach(row => {
    row.querySelector(".filament-td").hidden = multiMaterial;
    row.querySelector(".remove").hidden = multiMaterial;
  });
}
setFilaments(defaults);
document.querySelector("#add-filament").addEventListener("click", () => addFilament());
document.querySelector("#color-rendering").addEventListener("change", updateMode);
document.querySelector("#h3c-max-colors").addEventListener("input", event => {
  document.querySelector("#h3c-color-value").value = event.target.value;
  updateMode();
});
document.querySelector("#color-mode").addEventListener("change", event => {
  filamentSets[currentMode] = readFilaments();
  currentMode = event.target.value;
  setFilaments(filamentSets[currentMode]);
  updateMode();
});

function readFileBase64(file, message) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.onerror = () => reject(new Error(message));
    reader.readAsDataURL(file);
  });
}

async function imagePayload(form) {
  const file = document.querySelector("#image").files[0];
  if (!file) throw new Error("Choose an image first.");
  if (file.size > 20 * 1024 * 1024) throw new Error("Image must be 20 MB or smaller.");
  const colorMode = document.querySelector("#color-mode").value;
  const filaments = readFilaments().map(filament => ({
    ...filament, name: filament.name.trim()
  }));
  if (colorMode === "cmyk" && filaments.length !== 4)
    throw new Error("The multi-material mode needs exactly four filaments.");
  if (colorMode === "h3c" && filaments.length !== 5)
    throw new Error("H3C color mixing needs five base filaments in White, Cyan, Magenta, Yellow, Black order.");
  if (colorMode === "tonal" && (filaments.length < 2 || filaments.length > 16))
    throw new Error("The tonal stack needs between 2 and 16 filaments.");
  const imageData = await readFileBase64(file, "Could not read the selected image.");
  const values = Object.fromEntries(new FormData(form).entries());
  const swapText = colorMode === "tonal" ? document.querySelector("#swap-at").value.trim() : "";
  const swaps = swapText ? swapText.split(/[,\s]+/).map(Number) : null;
  return {
    filename: file.name,
    image: imageData,
    color_mode: colorMode,
    h3c_max_colors: Number(document.querySelector("#h3c-max-colors").value),
    color_rendering: document.querySelector("#color-rendering").value,
    settings: {
      width: Number(values.width),
      resolution: Number(values.resolution),
      layer_height: Number(values.layer_height),
      base: Number(values.base),
      max_height: Number(values.max_height),
      invert: document.querySelector('[name="invert"]').checked
    },
    filaments,
    swap_at: swaps
  };
}

// ---------------------------------------------------------------- light box
const H3C_BASE_NAMES = ["White", "Cyan", "Magenta", "Yellow", "Black"];
const lightBox = {file: null, analysis: null, request: 0};
const $ = selector => document.querySelector(selector);

function outputType() {
  return document.querySelector('[name="output_type"]:checked').value;
}
function updateOutputType() {
  const light = outputType() === "light_box";
  $("#image-form").hidden = light;
  $("#light-box-form").hidden = !light;
  $("#image").required = !light;
  $("#generate").textContent = light ? "Generate light box" : "Generate print files";
  $("#result").style.display = "none";
  errorBox.textContent = "";
}
function updatePrinter() {
  const p2s = $("#lb-printer").value === "p2s";
  $("#lb-ams-setting").hidden = !p2s;
  const mixed = $('#lb-method option[value="mixed"]');
  mixed.disabled = p2s;
  if (p2s && $("#lb-method").value === "mixed") $("#lb-method").value = "direct";
  $("#lb-method-hint").textContent = $("#lb-method").value === "mixed"
    ? "Each logo color is mixed from White, Cyan, Magenta, Yellow, and Black. Mixes are estimated for front lighting and may look darker when lit from behind."
    : "Slot 1 is white (diffuser and enclosure) and the last slot is black (background). The slots in between hold your translucent logo filaments." +
      (p2s ? " The mixed method needs the H3C." : "");
}
function lightBoxPrinterSettings() {
  return {
    printer: $("#lb-printer").value,
    ams_units: Number($("#lb-ams").value),
    color_method: $("#lb-method").value
  };
}
function slotLabel(number, count, method) {
  if (method === "mixed") {
    let label = `Slot ${number}: ${H3C_BASE_NAMES[number - 1]} base`;
    if (number === 1) label += " (also diffuser and enclosure)";
    if (number === count) label += " (also background)";
    return label;
  }
  if (number === 1) return "Slot 1: White (diffuser and enclosure)";
  if (number === count) return `Slot ${number}: Black (background)`;
  return `Slot ${number}: logo filament`;
}
function renderLogoColors(analysis) {
  const mapping = $("#lb-mapping");
  mapping.replaceChildren();
  analysis.colors.forEach((color, index) => {
    const row = document.createElement("div");
    row.className = "mapping-row";
    const swatch = document.createElement("div");
    swatch.className = "swatch";
    swatch.style.background = color.color;
    const text = document.createElement("div");
    text.textContent = `${color.color} (${(color.share * 100).toFixed(1)}% of the logo)` +
      (index === analysis.proposed_background ? ", proposed background" : "");
    const select = document.createElement("select");
    select.className = "lb-target";
    select.setAttribute("aria-label", `Target for logo color ${color.color}`);
    const options = [["background", "Background (dark)"]];
    if (analysis.color_method === "mixed") options.push(["mixed", "Mixed color"]);
    for (let number = 1; number <= analysis.slot_count; number++)
      options.push([String(number), slotLabel(number, analysis.slot_count, analysis.color_method)]);
    for (const [value, label] of options) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      select.append(option);
    }
    select.value = String(analysis.mapping[index]);
    select.addEventListener("change", updateMerges);
    row.append(swatch, text, select);
    mapping.append(row);
  });

  const slots = $("#lb-slots");
  slots.replaceChildren();
  analysis.slot_colors.forEach((color, index) => {
    const row = document.createElement("label");
    row.className = "slot-row";
    row.textContent = slotLabel(index + 1, analysis.slot_count, analysis.color_method);
    const input = document.createElement("input");
    input.type = "color";
    input.className = "lb-slot";
    input.value = color;
    row.append(input);
    slots.append(row);
  });
  $("#lb-slots-hint").textContent = analysis.color_method === "mixed"
    ? "Set the five H3C base filament colors. Recipes are calculated from these colors."
    : "Set each slot to the color of the spool you will load. The preview uses these colors.";
  $("#lb-colors").hidden = false;
  updateMerges();
}
function readMapping() {
  return [...document.querySelectorAll(".lb-target")].map(select =>
    select.value === "background" || select.value === "mixed" ? select.value : Number(select.value));
}
function readSlotColors() {
  return [...document.querySelectorAll(".lb-slot")].map(input => input.value);
}
function updateMerges() {
  const analysis = lightBox.analysis;
  if (!analysis) return;
  const groups = {};
  readMapping().forEach((target, index) => {
    if (typeof target === "number") (groups[target] = groups[target] || []).push(analysis.colors[index].color);
  });
  const messages = Object.entries(groups)
    .filter(([, colors]) => colors.length > 1)
    .map(([slot, colors]) => `${colors.join(", ")} will print as one color in slot ${slot}.`);
  if (readMapping().every(target => target === "background"))
    messages.push("Every color is set to Background, so nothing will glow.");
  const box = $("#lb-merges");
  box.textContent = messages.join(" ");
  box.hidden = messages.length === 0;
}
async function analyzeLogo() {
  if (!lightBox.file) return;
  const request = ++lightBox.request;
  const status = $("#status");
  errorBox.textContent = "";
  status.textContent = "Detecting logo colors...";
  try {
    if (lightBox.file.size > 20 * 1024 * 1024) throw new Error("Image must be 20 MB or smaller.");
    const image = await readFileBase64(lightBox.file, "Could not read the selected logo.");
    const response = await fetch("/api/analyze-logo", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({filename: lightBox.file.name, image, light_box: lightBoxPrinterSettings()})
    });
    const result = await response.json();
    if (request !== lightBox.request) return;
    if (!response.ok) throw new Error(result.error || "The logo could not be analyzed.");
    lightBox.analysis = result;
    renderLogoColors(result);
    status.textContent = "";
  } catch (error) {
    if (request !== lightBox.request) return;
    lightBox.analysis = null;
    $("#lb-colors").hidden = true;
    errorBox.textContent = error.message;
    status.textContent = "";
  }
}
async function lightBoxPayload() {
  if (!lightBox.file) throw new Error("Choose a PNG logo first.");
  if (!lightBox.analysis) throw new Error("The logo colors have not been detected yet. Choose the logo again.");
  return {
    output_type: "light_box",
    filename: lightBox.file.name,
    image: await readFileBase64(lightBox.file, "Could not read the selected logo."),
    light_box: {
      ...lightBoxPrinterSettings(),
      mapping: readMapping(),
      slots: readSlotColors(),
      box_width: Number($("#lb-width").value),
      wall_thickness: Number($("#lb-wall").value),
      strip_width: Number($("#lb-strip").value),
      mount: $("#lb-mount").value,
      clearance: Number($("#lb-clearance").value)
    }
  };
}
document.querySelectorAll('[name="output_type"]').forEach(radio =>
  radio.addEventListener("change", updateOutputType));
for (const id of ["#lb-printer", "#lb-ams", "#lb-method"])
  $(id).addEventListener("change", () => { updatePrinter(); analyzeLogo(); });
$("#lb-logo").addEventListener("change", event => {
  lightBox.file = event.target.files[0] || null;
  lightBox.analysis = null;
  $("#lb-colors").hidden = true;
  analyzeLogo();
});
updatePrinter();

document.querySelector("#form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  errorBox.textContent = "";
  document.querySelector("#result").style.display = "none";
  const button = document.querySelector("#generate");
  const status = document.querySelector("#status");
  button.disabled = true;
  status.textContent = "Generating files...";
  try {
    const payload = outputType() === "light_box" ? await lightBoxPayload() : await imagePayload(form);
    const response = await fetch("/api/generate", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Generation failed.");
    document.querySelector("#preview").src = "data:image/png;base64," + result.preview;
    document.querySelector("#swaps").textContent = result.swaps;
    document.querySelector("#details-heading").textContent = result.details_heading;
    document.querySelector("#result-hint").textContent = result.result_hint;
    document.querySelector("#download").textContent = result.download_label;
    if (downloadUrl) URL.revokeObjectURL(downloadUrl);
    const zipResponse = await fetch(result.download_url);
    if (!zipResponse.ok) throw new Error("Files were generated, but the download could not be prepared.");
    downloadUrl = URL.createObjectURL(await zipResponse.blob());
    const link = document.querySelector("#download");
    link.href = downloadUrl;
    link.download = result.download_name;
    document.querySelector("#result").style.display = "block";
    status.textContent = "Done.";
  } catch (error) {
    errorBox.textContent = error.message;
    status.textContent = "";
  } finally {
    button.disabled = false;
  }
});
</script>
</body>
</html>
"""


@app.errorhandler(RequestEntityTooLarge)
def request_too_large(_error):
    return jsonify(error="Request must be between 1 byte and 28 MB."), 413


@app.get("/")
def index():
    return PAGE


@app.get("/download/<token>")
def download(token):
    with DOWNLOADS_LOCK:
        item = DOWNLOADS.pop(token, None)
    if item is None:
        return "Download expired or not found", 404
    filename, content = item
    return send_file(
        io.BytesIO(content),
        mimetype="application/zip",
        as_attachment=True,
        download_name=filename,
    )


@app.post("/api/analyze-logo")
def analyze_logo_api():
    length = request.content_length
    if length is None or length <= 0 or length > MAX_REQUEST_BYTES:
        return jsonify(error="Request must be between 1 byte and 28 MB."), 413
    try:
        payload = json.loads(request.get_data(cache=False))
        analysis = analyze_logo_output(payload)
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        return jsonify(error=str(exc)), 400
    except OSError as exc:
        return jsonify(error=f"Could not process the logo: {exc}"), 400
    return jsonify(analysis)


@app.post("/api/generate")
def generate_api():
    length = request.content_length
    if length is None or length <= 0 or length > MAX_REQUEST_BYTES:
        return jsonify(error="Request must be between 1 byte and 28 MB."), 413
    try:
        payload = json.loads(request.get_data(cache=False))
        generated = generate_output(payload)
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        return jsonify(error=str(exc)), 400
    except OSError as exc:
        return jsonify(error=f"Could not process the image: {exc}"), 400

    token = uuid.uuid4().hex
    with DOWNLOADS_LOCK:
        DOWNLOADS.clear()
        DOWNLOADS[token] = (generated.download_name, generated.archive)
    return jsonify(
        preview=generated.preview,
        swaps=generated.swaps,
        details_heading=generated.details_heading,
        download_label=generated.download_label,
        result_hint=generated.result_hint,
        download_url=f"/download/{token}",
        download_name=generated.download_name,
    )


def main():
    print("Filament Painter is running at http://127.0.0.1:8000")
    print("Press Ctrl+C to stop.")
    app.run(host="127.0.0.1", port=8000, threaded=True)


if __name__ == "__main__":
    main()
