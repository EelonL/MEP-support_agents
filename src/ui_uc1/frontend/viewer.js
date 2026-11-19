import { Engine } from "@babylonjs/core/Engines/engine";
import { Scene } from "@babylonjs/core/scene";
import { ArcRotateCamera } from "@babylonjs/core/Cameras/arcRotateCamera";
import { HemisphericLight } from "@babylonjs/core/Lights/hemisphericLight";
import { DirectionalLight } from "@babylonjs/core/Lights/directionalLight";
import { Mesh } from "@babylonjs/core/Meshes/mesh";
import { MeshBuilder } from "@babylonjs/core/Meshes/meshBuilder";
import { VertexData } from "@babylonjs/core/Meshes/mesh.vertexData";
import { StandardMaterial } from "@babylonjs/core/Materials/standardMaterial";
import { Matrix, Vector3 } from "@babylonjs/core/Maths/math.vector";
import { Color3, Color4 } from "@babylonjs/core/Maths/math.color";
import { PointerEventTypes } from "@babylonjs/core/Events/pointerEvents";
import "@babylonjs/core/Culling/ray";

const COLORS = { DUCT: "#22d3ee", PIPE: "#fb923c", CABLE: "#a3e635", "": "#94a3b8" };
const EDGE_COLORS = { IFC_PORT: "#c4b5fd", IFC_CONNECTS_ELEMENTS: "#93c5fd", GEOMETRIC_INFERENCE: "#fbbf24" };
const CASE_LABELS = { duct: "Supply air duct 302TK01" };
let viewer = null;
let requestNumber = 0;
let pendingSelection = null;
let pendingController = null;

function color(hex) { return Color3.FromHexString(hex); }
function point(xyz, origin) {
  return new Vector3(xyz[0] - origin[0], xyz[2] - origin[2], -(xyz[1] - origin[1]));
}
function material(scene, name, hex, alpha = 1) {
  const result = new StandardMaterial(name, scene);
  result.diffuseColor = color(hex);
  result.emissiveColor = color(hex).scale(0.13);
  result.specularColor = new Color3(0.12, 0.16, 0.20);
  result.alpha = alpha;
  result.backFaceCulling = false;
  return result;
}
function clearViewer() {
  if (!viewer) return;
  for (const buttonId of ["babylon-fit", "babylon-links", "babylon-issues", "babylon-xray"]) {
    const button = document.getElementById(buttonId);
    if (button) button.onclick = null;
  }
  viewer.resizeObserver.disconnect();
  viewer.canvas.removeEventListener("wheel", viewer.onWheel, true);
  for (const eventName of ["pointerdown", "pointermove", "pointerup"]) {
    viewer.canvas.removeEventListener(eventName, viewer.requestRender);
  }
  viewer.canvas.removeEventListener("click", viewer.onIssueClick, true);
  viewer.engine.stopRenderLoop();
  viewer.scene.dispose();
  viewer.engine.dispose();
  viewer.canvas.remove();
  viewer.issueCanvas.remove();
  viewer.loadingMessage?.remove();
  viewer.emptyMessage?.remove();
  viewer = null;
}
function showPlaceholder(message) {
  const host = document.getElementById("babylon-host");
  if (!host) return;
  const label = document.createElement("div");
  label.className = "babylon-empty";
  label.textContent = message;
  host.replaceChildren(label);
}
function fitCamera(v) {
  const min = Number.isFinite(v.focusMin.x) ? v.focusMin : v.min;
  const max = Number.isFinite(v.focusMax.x) ? v.focusMax : v.max;
  const { camera } = v;
  const center = min.add(max).scale(0.5);
  const extent = max.subtract(min);
  const diagonal = Math.max(extent.length(), 1);
  camera.setTarget(center);
  camera.radius = Math.max(diagonal * 1.4, 2);
  camera.lowerRadiusLimit = 0.0001;
  camera.upperRadiusLimit = null;
  camera.minZ = 0.01;
  camera.maxZ = Math.max(diagonal * 100, 1000);
  camera.alpha = -Math.PI / 3;
  camera.beta = Math.PI / 3.1;
}
function addBounds(v, p, focus = false) {
  v.min = Vector3.Minimize(v.min, p);
  v.max = Vector3.Maximize(v.max, p);
  if (focus) {
    v.focusMin = Vector3.Minimize(v.focusMin, p);
    v.focusMax = Vector3.Maximize(v.focusMax, p);
  }
}
function isCameraFocus(node, caseName) {
  if (!node || node.category !== "SEGMENT") return false;
  return node.ifc_class === "IfcDuctSegment";
}
function drawIssueOverlay(v) {
  const ctx = v.issueContext;
  if (!ctx) return;
  const width = v.canvas.clientWidth;
  const height = v.canvas.clientHeight;
  if (!width || !height) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const state = [width, height, dpr, v.issuesVisible, v.selectedIssue, v.camera.alpha,
    v.camera.beta, v.camera.radius, v.camera.target.x, v.camera.target.y, v.camera.target.z].join("|");
  if (state === v.lastIssueState) return;
  v.lastIssueState = state;
  if (v.issueCanvas.width !== Math.round(width * dpr) || v.issueCanvas.height !== Math.round(height * dpr)) {
    v.issueCanvas.width = Math.round(width * dpr);
    v.issueCanvas.height = Math.round(height * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  for (const issue of v.issues) issue.screen = null;
  if (!v.issuesVisible && !v.selectedIssue) return;
  const viewport = v.camera.viewport.toGlobal(width, height);
  const transform = v.scene.getTransformMatrix();
  const forward = v.camera.target.subtract(v.camera.position);
  for (const issue of [...v.issues.filter(item => item.target !== v.selectedIssue),
                       ...v.issues.filter(item => item.target === v.selectedIssue)]) {
    if (!v.issuesVisible && issue.target !== v.selectedIssue) continue;
    if (Vector3.Dot(issue.position.subtract(v.camera.position), forward) <= 0) continue;
    const screen = Vector3.Project(issue.position, Matrix.IdentityReadOnly, transform, viewport);
    if (!Number.isFinite(screen.x) || !Number.isFinite(screen.y) || screen.z < 0 || screen.z > 1 ||
        screen.x < -10 || screen.x > width + 10 || screen.y < -10 || screen.y > height + 10) continue;
    issue.screen = screen;
    const selected = issue.target === v.selectedIssue;
    ctx.beginPath();
    if (selected) {
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, 18, 0, Math.PI * 2);
      ctx.fillStyle = "#facc1540";
      ctx.fill();
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, 13, 0, Math.PI * 2);
      ctx.lineWidth = 3;
      ctx.strokeStyle = "#facc15";
      ctx.stroke();
    }
    ctx.beginPath();
    ctx.arc(screen.x, screen.y, selected ? 8 : 5, 0, Math.PI * 2);
    ctx.fillStyle = selected ? "#facc15" : "#f43f5e";
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = selected ? "#111827" : "#fff7ed";
    ctx.stroke();
  }
}
async function makeViewer(payload, current) {
  const host = document.getElementById("babylon-host");
  if (!host) throw new Error("Babylon viewer container is unavailable");
  clearViewer();
  const canvas = document.createElement("canvas");
  canvas.className = "babylon-canvas";
  canvas.setAttribute("aria-label", "BIM4LCA 3D model");
  const issueCanvas = document.createElement("canvas");
  issueCanvas.className = "babylon-issues-canvas";
  issueCanvas.setAttribute("aria-hidden", "true");
  const loadingMessage = document.createElement("div");
  loadingMessage.className = "babylon-build-overlay";
  loadingMessage.textContent = `Preparing ${CASE_LABELS[payload.case] || payload.case} geometry…`;
  host.replaceChildren(canvas, issueCanvas, loadingMessage);
  const engine = new Engine(canvas, true, { preserveDrawingBuffer: false, stencil: true });
  const scene = new Scene(engine);
  scene.useRightHandedSystem = true;
  scene.skipPointerMovePicking = true;
  scene.clearColor = new Color4(0.055, 0.087, 0.14, 1);
  // Connection centres often lie inside opaque IFC solids. Draw their lines
  // after the solids with a fresh depth buffer so the toggle is visible.
  scene.setRenderingAutoClearDepthStencil(1, true);
  const camera = new ArcRotateCamera("UC1 camera", -Math.PI / 3, Math.PI / 3.1, 15, Vector3.Zero(), scene);
  camera.inputs.removeByType("ArcRotateCameraMouseWheelInput");
  camera.attachControl(canvas, false);
  camera.panningSensibility = 85;
  camera.minZ = 0.01;
  let renderUntil = 0;
  const requestRender = () => { renderUntil = performance.now() + 750; };
  const onWheel = event => {
    event.preventDefault();
    event.stopPropagation();
    const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvas.clientHeight : 1);
    camera.inertialRadiusOffset = 0;
    camera.radius = Math.max(0.0001, camera.radius * Math.exp(pixels * 0.0015));
    camera.minZ = Math.max(0.000001, Math.min(0.01, camera.radius * 0.01));
    camera.maxZ = Math.max(1, camera.radius * 50);
    requestRender();
  };
  canvas.addEventListener("wheel", onWheel, { passive: false, capture: true });
  for (const eventName of ["pointerdown", "pointermove", "pointerup"]) {
    canvas.addEventListener(eventName, requestRender);
  }
  const hemi = new HemisphericLight("Soft fill", new Vector3(0, 1, 0), scene);
  hemi.intensity = 0.95;
  const sun = new DirectionalLight("Model light", new Vector3(-0.45, -1, 0.3), scene);
  sun.intensity = 0.75;
  const resizeObserver = new ResizeObserver(() => { engine.resize(); requestRender(); });
  resizeObserver.observe(host);
  const v = { engine, scene, camera, canvas, issueCanvas, issueContext: issueCanvas.getContext("2d"), loadingMessage,
    resizeObserver, onWheel, requestRender, min: new Vector3(Infinity, Infinity, Infinity),
    max: new Vector3(-Infinity, -Infinity, -Infinity), focusMin: new Vector3(Infinity, Infinity, Infinity),
    focusMax: new Vector3(-Infinity, -Infinity, -Infinity), meshes: new Map(), connections: [], issues: [],
    materials: {}, xray: false, connectionsVisible: false, selectedMesh: null, selectedOriginal: null, selectedIssue: null,
    issuesVisible: true, lastIssueState: null,
    caseName: payload.case, meshCount: payload.meshes.length, missingCount: payload.missing_meshes.length };
  viewer = v;
  let sliceStarted = performance.now();
  let lastProgress = 0;
  async function yieldForUI(done, total, phase = "meshes") {
    const now = performance.now();
    if (now - sliceStarted < 12) return true;
    loadingMessage.textContent = `Preparing ${CASE_LABELS[payload.case] || payload.case}: ${done}/${total} ${phase}…`;
    if (now - lastProgress > 500) {
      updateStatus(loadingMessage.textContent);
      lastProgress = now;
    }
    await new Promise(resolve => requestAnimationFrame(resolve));
    sliceStarted = performance.now();
    return current === requestNumber;
  }
  async function computeNormalsInChunks(positions, indices, meshIndex) {
    const normals = new Float32Array(positions.length);
    for (let start = 0; start < indices.length; start += 6000) {
      const stop = Math.min(start + 6000, indices.length);
      for (let i = start; i < stop; i += 3) {
        const a = indices[i] * 3;
        const b = indices[i + 1] * 3;
        const c = indices[i + 2] * 3;
        const abx = positions[b] - positions[a];
        const aby = positions[b + 1] - positions[a + 1];
        const abz = positions[b + 2] - positions[a + 2];
        const acx = positions[c] - positions[a];
        const acy = positions[c + 1] - positions[a + 1];
        const acz = positions[c + 2] - positions[a + 2];
        const nx = aby * acz - abz * acy;
        const ny = abz * acx - abx * acz;
        const nz = abx * acy - aby * acx;
        normals[a] += nx; normals[a + 1] += ny; normals[a + 2] += nz;
        normals[b] += nx; normals[b + 1] += ny; normals[b + 2] += nz;
        normals[c] += nx; normals[c + 1] += ny; normals[c + 2] += nz;
      }
      if (!await yieldForUI(meshIndex + 1, payload.meshes.length, "mesh triangles")) return null;
    }
    for (let start = 0; start < normals.length; start += 12000) {
      const stop = Math.min(start + 12000, normals.length);
      for (let i = start; i < stop; i += 3) {
        const length = Math.hypot(normals[i], normals[i + 1], normals[i + 2]);
        if (length > 0) {
          normals[i] /= length; normals[i + 1] /= length; normals[i + 2] /= length;
        }
      }
      if (!await yieldForUI(meshIndex + 1, payload.meshes.length, "mesh normals")) return null;
    }
    return normals;
  }
  const origin = payload.origin_m.value;
  for (const [domain, hex] of Object.entries(COLORS)) v.materials[domain] = material(scene, domain || "Unknown", hex);
  v.materials.selected = material(scene, "Selected", "#facc15");
  v.materials.ghost = material(scene, "Missing mesh proxy", "#94a3b8", 0.35);
  const byId = new Map(payload.nodes.map(n => [n.id, n]));

  for (const [index, row] of payload.meshes.entries()) {
    if (current !== requestNumber) return null;
    const node = byId.get(row.uid);
    const focus = isCameraFocus(node, payload.case);
    const positions = row.positions_local_m;
    const transformed = new Array(positions.length);
    const low = [Infinity, Infinity, Infinity];
    const high = [-Infinity, -Infinity, -Infinity];
    for (let start = 0; start < positions.length; start += 12000) {
      const stop = Math.min(start + 12000, positions.length);
      for (let i = start; i < stop; i += 3) {
        transformed[i] = positions[i];
        transformed[i + 1] = positions[i + 2];
        transformed[i + 2] = -positions[i + 1];
        for (let axis = 0; axis < 3; axis++) {
          low[axis] = Math.min(low[axis], transformed[i + axis]);
          high[axis] = Math.max(high[axis], transformed[i + axis]);
        }
      }
      if (!await yieldForUI(index + 1, payload.meshes.length, "mesh vertices")) return null;
    }
    addBounds(v, new Vector3(...low), focus);
    addBounds(v, new Vector3(...high), focus);
    const mesh = new Mesh(row.uid, scene);
    const data = new VertexData();
    data.positions = transformed;
    data.indices = row.indices;
    const normals = await computeNormalsInChunks(transformed, row.indices, index);
    if (normals === null || current !== requestNumber) return null;
    data.normals = normals;
    data.applyToMesh(mesh);
    mesh.material = v.materials[node?.domain || ""];
    mesh.metadata = { uid: row.uid, target: JSON.stringify(["node", row.uid]),
      label: `${node?.name || node?.ifc_class || "IFC element"} · ${node?.category || "element"}` };
    v.meshes.set(row.uid, mesh);
    if (!await yieldForUI(index + 1, payload.meshes.length)) return null;
  }
  // IFC geometry can fail for an individual element. A muted sphere makes that
  // gap visible without pretending that the sphere is the IFC shape.
  for (const [index, node] of payload.nodes.entries()) {
    if (current !== requestNumber) return null;
    if (v.meshes.has(node.id) || !node.ref_xyz) {
      if (!await yieldForUI(index + 1, payload.nodes.length, "references")) return null;
      continue;
    }
    const mesh = MeshBuilder.CreateSphere(`proxy:${node.id}`, { diameter: 0.2, segments: 8 }, scene);
    mesh.position = point(node.ref_xyz, origin);
    mesh.material = v.materials.ghost;
    mesh.metadata = { uid: node.id, target: JSON.stringify(["node", node.id]),
      label: `${node.name || node.ifc_class} · IFC mesh unavailable (reference point only)` };
    v.meshes.set(node.id, mesh);
    addBounds(v, mesh.position, isCameraFocus(node, payload.case));
    if (!await yieldForUI(index + 1, payload.nodes.length, "references")) return null;
  }
  for (const [index, edge] of payload.edges.entries()) {
    if (current !== requestNumber) return null;
    const a = byId.get(edge.u)?.ref_xyz;
    const b = byId.get(edge.v)?.ref_xyz;
    if (!a || !b) {
      if (!await yieldForUI(index + 1, payload.edges.length, "connections")) return null;
      continue;
    }
    const points = [point(a, origin), point(b, origin)];
    const inferred = edge.source === "GEOMETRIC_INFERENCE";
    const link = inferred
      ? MeshBuilder.CreateDashedLines(`link:${edge.u}:${edge.v}`, { points, dashSize: 0.12, gapSize: 0.08, dashNb: 24 }, scene)
      : MeshBuilder.CreateLines(`link:${edge.u}:${edge.v}`, { points }, scene);
    link.color = color(edge.ambiguous ? "#fb7185" : (EDGE_COLORS[edge.source] || "#94a3b8"));
    link.isPickable = false;
    link.renderingGroupId = 1;
    link.setEnabled(false);
    v.connections.push(link);
    if (!await yieldForUI(index + 1, payload.edges.length, "connections")) return null;
  }
  for (const [index, item] of payload.issues.entries()) {
    if (current !== requestNumber) return null;
    v.issues.push({ position: point(item.xyz, origin), target: item.target, element: item.element,
      label: `Review: ${item.kind} · ${item.element}`, screen: null });
    if (!await yieldForUI(index + 1, payload.issues.length, "issues")) return null;
  }
  if (!Number.isFinite(v.min.x)) {
    v.min = new Vector3(-1, -1, -1);
    v.max = new Vector3(1, 1, 1);
  }
  fitCamera(v);
  requestAnimationFrame(() => engine.resize());
  if (!payload.meshes.length) {
    const message = document.createElement("div");
    message.className = "babylon-empty";
    message.textContent = "No solid IFC geometry was available for this view. Check the mesh count below or open the topology diagram.";
    host.appendChild(message);
    v.emptyMessage = message;
  }
  const onIssueClick = event => {
    const bounds = canvas.getBoundingClientRect();
    const x = event.clientX - bounds.left;
    const y = event.clientY - bounds.top;
    let issueHit = null;
    let bestDistance = 100;
    if (v.issuesVisible || v.selectedIssue) {
      for (const issue of v.issues) {
        if (!v.issuesVisible && issue.target !== v.selectedIssue) continue;
        if (!issue.screen) continue;
        const distance = (issue.screen.x - x) ** 2 + (issue.screen.y - y) ** 2;
        if (distance < (issue.target === v.selectedIssue ? 225 : bestDistance)) {
          bestDistance = distance;
          issueHit = issue;
        }
      }
    }
    if (issueHit) {
      const hover = document.getElementById("babylon-hover");
      if (hover) hover.textContent = issueHit.label;
      window.dash_clientside?.set_props?.("selected-target", { data: issueHit.target });
    }
  };
  canvas.addEventListener("click", onIssueClick, true);
  v.onIssueClick = onIssueClick;
  scene.onPointerObservable.add(event => {
    if (event.type !== PointerEventTypes.POINTERPICK) return;
    const pointer = event.event;
    if (pointer && v.issues.some(issue => issue.screen &&
        (v.issuesVisible || issue.target === v.selectedIssue) &&
        (issue.screen.x - (pointer.clientX - canvas.getBoundingClientRect().left)) ** 2 +
        (issue.screen.y - (pointer.clientY - canvas.getBoundingClientRect().top)) ** 2 < 225)) return;
    const picked = event.pickInfo?.pickedMesh;
    const hover = document.getElementById("babylon-hover");
    if (hover) hover.textContent = picked?.metadata?.label || "Drag to rotate · wheel to zoom · right-drag to pan";
    if (picked?.metadata?.target) {
      window.dash_clientside?.set_props?.("selected-target", { data: picked.metadata.target });
    }
  });
  for (const [buttonId, action] of [
    ["babylon-fit", () => fitCamera(v)],
    ["babylon-links", () => {
      const hover = document.getElementById("babylon-hover");
      if (!v.connections.length) {
        if (hover) hover.textContent = `No connection lines: ${payload.edges.length} topology edges have no pair of reference points.`;
        return;
      }
      v.connectionsVisible = !v.connectionsVisible;
      for (const link of v.connections) link.setEnabled(v.connectionsVisible);
      document.getElementById("babylon-links")?.setAttribute("aria-pressed", String(v.connectionsVisible));
      if (hover) hover.textContent = v.connectionsVisible
        ? `Showing ${v.connections.length} connection lines (${payload.edges.length - v.connections.length} without endpoint locations)`
        : "Connections hidden · drag to rotate · wheel to zoom";
    }],
    ["babylon-issues", () => {
      v.issuesVisible = !v.issuesVisible;
      v.lastIssueState = null;
      document.getElementById("babylon-issues")?.setAttribute("aria-pressed", String(v.issuesVisible));
    }],
    ["babylon-xray", () => {
      v.xray = !v.xray;
      for (const key of Object.keys(COLORS)) v.materials[key].alpha = v.xray ? 0.35 : 1;
      document.getElementById("babylon-xray")?.setAttribute("aria-pressed", String(v.xray));
    }],
  ]) {
    const button = document.getElementById(buttonId);
    if (button) {
      button.onclick = () => { action(); requestRender(); };
      if (buttonId !== "babylon-fit") button.setAttribute("aria-pressed", String(buttonId === "babylon-issues"));
    }
  }
  selectTarget(pendingSelection);
  if (current !== requestNumber) return null;
  requestRender();
  engine.runRenderLoop(() => {
    if (performance.now() >= renderUntil) return;
    scene.render();
    drawIssueOverlay(v);
  });
  loadingMessage.remove();
  v.loadingMessage = null;
  return `3D model: ${payload.meshes.length} IFC meshes, ${payload.missing_meshes.length} without a mesh, ${v.connections.length}/${payload.edges.length} connection lines available. Coordinates are in metres.`;
}
function selectTarget(token) {
  pendingSelection = token;
  if (!viewer) return;
  const v = viewer;
  v.requestRender();
  if (v.selectedMesh) v.selectedMesh.material = v.selectedOriginal;
  v.selectedMesh = null;
  v.selectedOriginal = null;
  v.selectedIssue = null;
  v.lastIssueState = null;
  let target;
  try { target = JSON.parse(token); } catch (_) { return; }
  let mesh = null;
  if (target?.[0] === "node") mesh = v.meshes.get(target[1]);
  if (target?.[0] === "issue" && v.issues.some(item => item.target === token)) {
    const issue = v.issues.find(item => item.target === token);
    v.selectedIssue = token;
    mesh = v.meshes.get(issue.element);
    v.camera.setTarget(issue.position);
    v.camera.radius = Math.max(2, Math.min(8, mesh?.getBoundingInfo()?.boundingBox?.extendSizeWorld?.length() * 8 || 3));
    v.lastIssueState = null;
    if (!mesh) return;
    v.selectedMesh = mesh;
    v.selectedOriginal = mesh.material;
    mesh.material = v.materials.selected;
    return;
  }
  if (!mesh) return;
  v.selectedMesh = mesh;
  v.selectedOriginal = mesh.material;
  mesh.material = v.materials.selected;
}
function updateStatus(message) {
  window.dash_clientside?.set_props?.("babylon-status", { children: message });
}
async function fetchCase(caseName, current) {
  const controller = new AbortController();
  pendingController = controller;
  const started = performance.now();
  try {
    const response = await fetch(`/uc1/meshes/${encodeURIComponent(caseName)}`, { signal: controller.signal });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.error || `Mesh request failed (${response.status})`);
    }
    const payload = await response.json();
    if (current !== requestNumber) return;
    const parsed = performance.now();
    const cache = response.headers.get("X-UC1-Cache") || "unknown";
    const seconds = response.headers.get("X-UC1-Seconds") || "?";
    const bytes = Number(response.headers.get("X-UC1-Bytes") || 0);
    const summary = await makeViewer(payload, current);
    if (current !== requestNumber || summary === null) return;
    const built = performance.now();
    updateStatus(`${summary} Server scene: ${cache} in ${seconds} s; payload: ${(bytes / 1_000_000).toFixed(1)} MB; transfer and JSON: ${((parsed - started) / 1000).toFixed(1)} s; Babylon setup: ${((built - parsed) / 1000).toFixed(1)} s.`);
  } catch (error) {
    if (current !== requestNumber) return;
    clearViewer();
    showPlaceholder(`3D model unavailable: ${error.message}`);
    updateStatus(`3D model unavailable: ${error.message}. The topology diagram remains available below.`);
  } finally {
    if (pendingController === controller) pendingController = null;
  }
}
function loadCase(caseName, ready) {
  const current = ++requestNumber;
  pendingController?.abort();
  pendingController = null;
  if (!ready) {
    clearViewer();
    showPlaceholder("Preparing the BIM4LCA case…");
    return "Preparing the BIM4LCA case for the 3D view.";
  }
  if (viewer?.caseName === caseName && viewer.canvas.isConnected) {
    return `3D model: ${viewer.meshCount} IFC meshes, ${viewer.missingCount} without a mesh. Scene already displayed.`;
  }
  const message = `Loading ${CASE_LABELS[caseName] || caseName} geometry…`;
  showPlaceholder(message);
  requestAnimationFrame(() => {
    if (current !== requestNumber) return;
    clearViewer();
    void fetchCase(caseName, current);
  });
  return message;
}
window.uc1Babylon = { loadCase, selectTarget };
