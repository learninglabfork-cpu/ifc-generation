// Draft / issued IFC viewer. Meshes are tessellated by the server (openings already cut).
import * as THREE from "three";
import { OrbitControls } from "/static/vendor/OrbitControls.js";

const STYLE = {
  IfcWall: { color: 0xd9d4c9, opacity: 1 },
  IfcSlab: { color: 0x98a2a6, opacity: 1 },
  IfcWindow: { color: 0x6fa3c7, opacity: 0.55 },
  IfcSpace: { color: 0x2f7d5b, opacity: 0.12 },
};
const HIGHLIGHT = 0x1f5f7a;

function decode(b64, Type) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Type(bytes.buffer);
}

export class ModelViewer {
  constructor(container, { onPick } = {}) {
    this.container = container;
    this.onPick = onPick;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.prepend(this.renderer.domElement);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(40, 1, 0.1, 5000);
    this.camera.up.set(0, 0, 1);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8a9086, 2.2));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(-60, -90, 120);
    this.scene.add(sun);
    this.group = new THREE.Group();
    this.scene.add(this.group);
    this.meshes = [];
    this.selected = null;
    this.raycaster = new THREE.Raycaster();
    this._resize = () => this.resize();
    window.addEventListener("resize", this._resize);
    this.renderer.domElement.addEventListener("pointerdown", (e) => (this._down = [e.clientX, e.clientY]));
    this.renderer.domElement.addEventListener("pointerup", (e) => this._click(e));
    this.resize();
    this._alive = true;
    const loop = () => {
      if (!this._alive) return;
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
      requestAnimationFrame(loop);
    };
    loop();
  }

  load(data) {
    this.group.clear();
    // Feasibility models hold only spaces: show them as solid massing.
    this.massing = !data.elements.some((e) => e.cls === "IfcWall");
    this.meshes = [];
    const box = new THREE.Box3();
    for (const el of data.elements) {
      const style = this.massing && el.cls === "IfcSpace" ? { color: 0xc7d3cc, opacity: 0.92 }
        : STYLE[el.cls] || { color: 0xbbbbbb, opacity: 1 };
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(decode(el.verts, Float32Array), 3));
      g.setIndex(new THREE.BufferAttribute(decode(el.faces, Uint32Array), 1));
      g.computeVertexNormals();
      const m = new THREE.MeshLambertMaterial({
        color: style.color, transparent: style.opacity < 1, opacity: style.opacity,
        depthWrite: style.opacity === 1, side: THREE.DoubleSide,
      });
      const mesh = new THREE.Mesh(g, m);
      mesh.userData = { ...el, baseColor: style.color };
      if (el.cls === "IfcWall" || el.cls === "IfcSlab" || (this.massing && el.cls === "IfcSpace")) {
        const edges = new THREE.LineSegments(new THREE.EdgesGeometry(g, 25),
          new THREE.LineBasicMaterial({ color: 0x55615f, transparent: true, opacity: 0.55 }));
        mesh.add(edges);
      }
      this.group.add(mesh);
      this.meshes.push(mesh);
      g.computeBoundingBox();
      box.union(g.boundingBox);
    }
    this.box = box;
    this.storeys = [...new Set(data.elements.map((e) => e.storey).filter(Boolean))];
    this.fit();
  }

  fit() {
    if (!this.box || this.box.isEmpty()) return;
    const c = this.box.getCenter(new THREE.Vector3());
    const size = this.box.getSize(new THREE.Vector3()).length();
    this.controls.target.copy(c);
    const dir = new THREE.Vector3(-0.55, -0.85, 0.5).normalize();
    const fitDist = (size / 2) / Math.sin(THREE.MathUtils.degToRad(this.camera.fov / 2));
    this.camera.position.copy(c).addScaledVector(dir, fitDist * 1.05);
    this.camera.near = size / 200;
    this.camera.far = size * 20;
    this.camera.updateProjectionMatrix();
  }

  setVisible(cls, visible) {
    for (const m of this.meshes) if (m.userData.cls === cls) m.visible = visible && this._storeyOk(m);
    this._vis = { ...(this._vis || {}), [cls]: visible };
  }

  showUpToStorey(name) {
    this._upto = name;
    for (const m of this.meshes) m.visible = (this._vis?.[m.userData.cls] ?? m.userData.cls !== "IfcSpace") && this._storeyOk(m);
  }

  _storeyOk(m) {
    if (!this._upto) return true;
    const order = this.storeys;
    return order.indexOf(m.userData.storey) <= order.indexOf(this._upto);
  }

  select(guid) {
    if (this.selected) this.selected.material.color.setHex(this.selected.userData.baseColor);
    this.selected = this.meshes.find((m) => m.userData.guid === guid) || null;
    if (this.selected) this.selected.material.color.setHex(HIGHLIGHT);
  }

  _click(e) {
    if (!this._down || Math.hypot(e.clientX - this._down[0], e.clientY - this._down[1]) > 4) return;
    const r = this.renderer.domElement.getBoundingClientRect();
    const p = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(p, this.camera);
    const hits = this.raycaster.intersectObjects(this.meshes.filter((m) => m.visible), false);
    const hit = hits.find((h) => h.object.userData.cls !== "IfcSpace") || hits[0];
    this.select(hit ? hit.object.userData.guid : null);
    this.onPick?.(hit ? hit.object.userData : null);
  }

  resize() {
    const { clientWidth: w, clientHeight: h } = this.container;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  dispose() {
    this._alive = false;
    window.removeEventListener("resize", this._resize);
    this.renderer.dispose();
  }
}
