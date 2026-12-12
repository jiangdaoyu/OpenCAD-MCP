// Offline document. All model text enters the DOM through textContent.
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const data = JSON.parse(byId('scene').textContent);
  const vec = (...xyz) => new THREE.Vector3(...xyz);
  const fmt = (n, digits = 3) => String(+n.toFixed(digits));
  const quantity = (v, units) => fmt(v, 5) + ' ' + units;
  const pressed = el => el.getAttribute('aria-pressed') === 'true';
  const press = (el, on) => el.setAttribute('aria-pressed', String(on));
  const write = text => { byId('readout').textContent = text; };
  const append = (target, tag, text = '') => {
    const el = document.createElement(tag);
    el.textContent = text;
    target.append(el);
    return el;
  };
  const failure = message => {
    byId('failure').hidden = false;
    byId('failure').textContent = message;
  };

  document.title = data.name + ' · OpenCAD';
  byId('title').textContent = data.name;
  byId('partCount').textContent = data.parts.length;
  byId('featureCount').textContent = data.features.length;
  byId('drawer').onclick = () => {
    const visible = byId('sidebar').classList.toggle('visible');
    byId('drawer').setAttribute('aria-expanded', String(visible));
  };
  data.size.forEach((value, i) => {
    const span = append(byId('size'), 'span');
    const label = append(span, 'b', 'XYZ'[i]);
    label.style.color = ['#aa4537', '#23705c', '#336ca4'][i];
    span.append(fmt(value));
  });
  for (const feature of data.features) {
    const el = append(byId('features'), 'details');
    el.className = 'feature';
    const name = feature.id + ' · ' + feature.op;
    append(el, 'summary', name).title = name;
    const inputs = feature.inputs?.length ? 'From ' + feature.inputs.join(', ') + '\n' : '';
    append(el, 'p', inputs + JSON.stringify(feature.args ?? {}, null, 2));
  }
  for (const [name, value] of Object.entries(data.parameters)) {
    append(byId('params'), 'dt', name);
    append(byId('params'), 'dd', typeof value === 'object' ? JSON.stringify(value) : value);
  }
  byId('features').parentElement.hidden = !data.features.length;
  byId('params').parentElement.hidden = !Object.keys(data.parameters).length;

  // These are CAD report values. Camera, mesh and clipping changes never
  // affect them. Preserve small tolerances and boundary failures verbatim.
  const checks = data.checks.map(check => {
    const {metric, component, measured, passed, target, tolerance} = check;
    const label = ['x','y','z'].includes(metric) ? metric.toUpperCase() + ' extent'
      : metric.replaceAll('_', ' ');
    const unit = metric === 'mass' ? 'kg' : metric === 'volume' ? 'mm³'
      : ['area','face_area'].includes(metric) ? 'mm²' : 'mm';
    const known = Number.isFinite(measured);
    const status = !known ? 'No result' : passed === true ? 'Pass' : passed === false ? 'Fail' : 'Unrated';
    const row = append(byId('checks'), 'div');
    row.className = 'check';
    const badge = append(row, 'strong', status);
    if (known && typeof passed === 'boolean') badge.className = passed ? 'pass' : 'fail';
    append(row, 'b', label + ' · ' + unit);
    const button = append(row, 'button', component ?? 'Whole model');
    button.disabled = true;
    const values = append(row, 'dl');
    const entry = (key, value) => {
      append(values, 'dt', key);
      append(values, 'dd', value);
    };
    entry('Target', target);
    entry('Tolerance', '±' + tolerance);
    entry('Measured', known ? measured : '—');
    if (known && Number.isFinite(check.error)) entry('Abs. error', check.error);
    if (check.selector) {
      const details = append(row, 'details');
      append(details, 'summary', 'Selectors');
      append(details, 'p', JSON.stringify(check.selector, null, 2));
      if (check.second) append(details, 'p', JSON.stringify(check.second, null, 2));
    }
    return {row, button, component, status, label};
  });
  byId('checkList').hidden = !checks.length;
  const passedCount = checks.filter(c => c.status === 'Pass').length;
  byId('checkCount').textContent = passedCount + ' / ' + checks.length + ' passed';

  if (data.precision_warning) {
    byId('precision').hidden = false;
    byId('precision').textContent = 'Large coordinates · float32 spacing near the scene limits is ' +
      quantity(data.float32_spacing_mm, 'mm') + '. Verify small gaps on the B-Rep.';
  }
  const viewport = byId('viewport');
  const scene = new THREE.Scene();
  const origin = vec(...data.origin);
  const diagonal = Math.max(vec(...data.size).length(), 1e-6);
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, diagonal / 10000, diagonal * 32);
  camera.up.set(0, 0, 1);
  camera.position.set(1, -1, 1).setLength(5 * diagonal);
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({antialias:true, alpha:true});
  } catch {
    failure('WebGL 2 is unavailable. Use a WebGL 2 browser or the exported PNG views.');
    return;
  }
  const canvas = renderer.domElement;
  canvas.setAttribute('aria-label', '3D model');
  canvas.addEventListener('webglcontextlost', () => failure('Graphics context lost. Reopen this file.'));
  viewport.append(canvas);
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  const controls = new THREE.OrbitControls(camera, canvas);
  controls.minZoom = 0.02;
  controls.maxZoom = 2000;
  controls.screenSpacePanning = true;
  const ray = new THREE.Raycaster();
  const light = new THREE.DirectionalLight(0xffffff, 2.2);
  const fill = new THREE.DirectionalLight(0xf1f8ff, 1.1);
  scene.add(light, fill, new THREE.HemisphereLight(0xffffff, 0xc6d5e4, 1.6));
  const markerLayer = new THREE.Group();
  const measureLayer = new THREE.Group();
  const old = new THREE.Group();
  old.visible = false;
  scene.add(markerLayer, measureLayer, old);
  const items = [];
  let selection = null;
  let highlight = null;
  let plane = null;
  let anchor = null;
  let pickMode = 'part';
  let sectionAxis = '';

  // One indexed draw call per component surface. Face records map triangle hits
  // back to B-Rep quantities without relying on stable topology indices.
  function surface(part, previous = false) {
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.Float32BufferAttribute(part.positions, 3));
    geom.setIndex(part.indices);
    geom.computeVertexNormals();
    const mat = previous
      ? new THREE.MeshBasicMaterial({
        color:0xf06728, transparent:true, opacity:0.25, side:THREE.DoubleSide,
        depthWrite:false, depthTest:false
      })
      : new THREE.MeshStandardMaterial({
        color:part.color, metalness:0.21, roughness:0.64, side:THREE.DoubleSide,
        polygonOffset:true, polygonOffsetFactor:1, polygonOffsetUnits:1
      });
    const mesh = new THREE.Mesh(geom, mat);
    mesh.position.fromArray(part.offset);
    return mesh;
  }
  for (const part of data.previous) old.add(surface(part, true));
  byId('compare').hidden = !data.previous.length;
  byId('explodeLabel').hidden = data.parts.length === 1;

  const branches = new Map();
  function assemblyRow(name) {
    const labels = name.split('.');
    const leaf = labels.pop();
    let node = byId('tree'), path = '';
    for (const label of labels) {
      path += '.' + label;
      if (!branches.has(path)) {
        const branch = append(node, 'details');
        branch.open = true;
        append(branch, 'summary', label);
        branches.set(path, branch);
      }
      node = branches.get(path);
    }
    return [append(node, 'div'), leaf];
  }
  data.parts.forEach((part, i) => {
    const group = new THREE.Group();
    const mesh = surface(part);
    const positions = [];
    for (const edge of part.edges) {
      edge.start = positions.length / 3;
      for (let j = 0; j < edge.points.length - 3; j += 3)
        positions.push(...edge.points.slice(j, j + 6));
      edge.end = positions.length / 3;
    }
    const lines = new THREE.BufferGeometry();
    lines.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
    const outline = new THREE.LineSegments(lines, new THREE.LineBasicMaterial({
      color:0x19354d, transparent:true, opacity:0.65
    }));
    outline.position.copy(mesh.position);
    group.add(mesh, outline);
    scene.add(group);
    const direction = vec(...part.bounds.slice(0,3)).lerp(vec(...part.bounds.slice(3)), 0.5).sub(origin);
    if (direction.length() < diagonal * 0.005) direction.set(0,0, (i+1) / data.parts.length - 0.5);
    else direction.setLength(0.4 + 0.6 * direction.length() / diagonal);
    const [row, label] = assemblyRow(part.name);
    row.className = 'part';
    const check = append(row, 'input');
    check.type = 'checkbox';
    check.checked = true;
    check.setAttribute('aria-label', 'Show ' + part.name);
    append(row, 'i').style.backgroundColor = '#' + part.color.toString(16).padStart(6, '0');
    const button = append(row, 'button', label);
    button.title = part.name;
    const item = {part, mesh, group, outline, direction, button, check};
    items.push(item);
    check.onchange = () => {
      group.visible = check.checked;
      clear();
      draw();
    };
    button.onclick = () => {
      group.visible = check.checked = true;
      stopMeasuring();
      select(item, 'part');
      if (byId('sidebar').classList.contains('visible')) byId('drawer').click();
    };
  });

  for (const {component, button, label, status} of checks) {
    const match = items.find(item => item.part.name === component);
    if (component != null && !match) {
      button.title = 'Component unavailable in this export';
      continue;
    }
    button.disabled = false;
    button.title = match ? 'Isolate and fit ' + component : 'Fit the entire model';
    button.onclick = () => {
      stopMeasuring();
      resetExplode();
      old.visible = false;
      press(byId('compare'), false);
      if (sectionAxis) document.querySelector('[data-axis=""]').click();
      for (const item of items) item.group.visible = item.check.checked = !match || item === match;
      if (match) select(match, 'part');
      fit();
      write(button.textContent + ' · ' + label + ' · ' + status);
      if (byId('sidebar').classList.contains('visible')) byId('drawer').click();
    };
  }

  function dot(position, radius, color) {
    const point = new THREE.Mesh(new THREE.SphereGeometry(radius, 16, 10),
      new THREE.MeshBasicMaterial({color, depthTest:false, transparent:true, depthWrite:false}));
    point.position.copy(position);
    point.renderOrder = 5;
    return point;
  }
  const conflicts = data.interference.filter(hit => hit.volume_mm3 > 0 && hit.center);
  byId('clashList').hidden = !conflicts.length;
  byId('clashCount').textContent = conflicts.length;
  conflicts.forEach(hit => {
    const point = vec(...hit.center).sub(origin);
    const marker = dot(point, diagonal / 90, 0xda3526);
    marker.userData.names = [hit.a, hit.b];
    markerLayer.add(marker);
    const text = hit.a + ' × ' + hit.b + ' · ' + quantity(hit.volume_mm3, 'mm³');
    append(byId('clashes'), 'button', text).onclick = () => {
      resetExplode();
      for (const item of items) {
        item.check.checked = item.group.visible = marker.userData.names.includes(item.part.name);
      }
      clear();
      fit();
      write(text + ' · centroid ' + hit.center.map(n => fmt(n)).join(', ') + ' mm');
    };
  });

  function triad() {
    const ctx = byId('triad').getContext('2d');
    ctx.clearRect(0,0,180,180);
    ctx.font = 'bold 22px sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.lineWidth = 4;
    const rotation = camera.quaternion.clone().invert();
    const axes = [vec(1,0,0), vec(0,1,0), vec(0,0,1)].map((a, i) => ({
      v:a.applyQuaternion(rotation), label:'XYZ'[i], color:['#ab493d','#157564','#2e69ab'][i]
    }));
    axes.sort((a,b) => a.v.z - b.v.z);
    for (const {v, label, color} of axes) {
      ctx.beginPath();
      ctx.moveTo(90,90);
      ctx.lineTo(90 + v.x * 55, 90 - v.y * 55);
      ctx.strokeStyle = ctx.fillStyle = color;
      ctx.stroke();
      ctx.fillText(label, 90 + v.x * 74, 90 - v.y * 74);
    }
  }
  function draw() {
    for (const marker of markerLayer.children) {
      marker.visible = !Number(byId('explode').value) && marker.userData.names.every(
        name => items.some(item => item.group.visible && item.part.name === name));
    }
    light.position.set(-0.4,0.9,1).applyQuaternion(camera.quaternion);
    fill.position.set(1,-0.1,0.5).applyQuaternion(camera.quaternion);
    renderer.render(scene, camera);
    triad();
    byId('status').textContent = items.filter(i => i.group.visible).length + ' / ' + items.length + ' visible';
    byId('scale').textContent = 'View width ' + quantity((camera.right-camera.left)/camera.zoom, 'mm');
  }
  function resize() {
    const w = viewport.clientWidth, h = viewport.clientHeight;
    if (!w || !h) return;
    const span = diagonal / 2;
    Object.assign(camera,{left:-span*w/h, right:span*w/h, top:span, bottom:-span});
    camera.updateProjectionMatrix();
    renderer.setSize(w,h,false);
    draw();
  }
  function fit() {
    const box = new THREE.Box3();
    for (const item of items) if (item.group.visible) box.expandByObject(item.group);
    if (old.visible) box.expandByObject(old);
    if (box.isEmpty()) { draw(); return; }
    const target = box.getCenter(vec());
    const offset = camera.position.clone().sub(controls.target);
    camera.position.copy(target).add(offset.setLength(5 * Math.max(diagonal, box.getSize(vec()).length())));
    camera.far = Math.max(diagonal, box.getSize(vec()).length()) * 16;
    controls.target.copy(target);
    controls.update();
    camera.updateMatrixWorld();
    const size = box.applyMatrix4(camera.matrixWorldInverse).getSize(vec());
    const margin = Math.max(document.querySelector('.tools').offsetHeight, 60) + 28;
    const vertical = Math.max(0.25, Math.min(0.77, 1 - 2 * margin / viewport.clientHeight));
    camera.zoom = Math.max(controls.minZoom, Math.min(controls.maxZoom,
      (camera.right-camera.left) * 0.86 / Math.max(size.x,1e-9),
      (camera.top-camera.bottom) * vertical / Math.max(size.y,1e-9)));
    camera.updateProjectionMatrix();
    draw();
  }
  function view(key) {
    const axes = {iso:[1,-1,1], top:[0,0,1], front:[0,-1,0], side:[1,0,0]};
    camera.position.set(...axes[key]).setLength(diagonal * 5).add(controls.target);
    // Tiny Y offset keeps the Z-up orbit well-defined at the north pole.
    if (key === 'top') camera.position.y -= diagonal * 1e-7;
    fit();
    document.querySelectorAll('[data-view]').forEach(el => press(el,el.dataset.view === key));
  }

  function dispose(obj) {
    obj.removeFromParent();
    obj.geometry.dispose();
    obj.material.dispose();
  }
  function clear() {
    if (selection) {
      press(selection.button,false);
      selection.mesh.material.emissive.setHex(0);
      for (const check of checks) check.row.classList.remove('related');
    }
    if (highlight) dispose(highlight);
    for (const obj of [...measureLayer.children]) dispose(obj);
    selection = anchor = highlight = null;
    write('');
  }
  function select(item, mode, hit) {
    clear();
    selection = item;
    press(item.button,true);
    const {part, mesh, group} = item;
    for (const check of checks) {
      if (check.component === part.name) check.row.classList.add('related');
    }
    let text = part.name;
    if (mode === 'part') {
      mesh.material.emissive.setHex(0x09472f);
      const size = part.bounds.slice(3).map((n,i) => fmt(n-part.bounds[i]));
      text += ' · ' + size.join(' × ') + ' mm · ' + part.volumes.length + (part.volumes.length === 1 ? ' solid' : ' solids');
    } else if (mode === 'edge') {
      const e = part.edges.find(e => e.start <= hit.index && hit.index < e.end);
      if (!e) return;
      const line = new THREE.BufferGeometry();
      line.setAttribute('position', new THREE.Float32BufferAttribute(e.points, 3));
      highlight = new THREE.Line(line, new THREE.LineBasicMaterial({color:0xff5017, depthTest:false}));
      text += ' · ' + e.kind + ' · length ' + quantity(e.length, 'mm');
    } else {
      let lo = 0, hi = part.faces.length;
      while (lo + 1 < hi) {
        const mid = Math.floor((lo + hi) / 2);
        if (part.faces[mid].first <= hit.faceIndex) lo = mid;
        else hi = mid;
      }
      const face = part.faces[lo];
      if (mode === 'body' && face.body === null) {
        write(face.owners.length ? 'Shared boundary of ' + face.owners.length +
          ' solids. Select an unshared face to identify the solid.' : 'This face has no solid body.');
        draw();
        return;
      }
      const geom = new THREE.BufferGeometry();
      geom.setAttribute('position', mesh.geometry.getAttribute('position').clone());
      const indices = [];
      part.faces.forEach((f,i) => {
        if (mode === 'face' ? f !== face : !f.owners.includes(face.body)) return;
        const end = 3 * (part.faces[i+1]?.first ?? part.indices.length / 3);
        for (let j = f.first * 3; j < end; j++) indices.push(part.indices[j]);
      });
      geom.setIndex(indices);
      highlight = new THREE.Mesh(geom,new THREE.MeshBasicMaterial({
        color:0x10b995, side:THREE.DoubleSide, polygonOffset:true, polygonOffsetFactor:-1, polygonOffsetUnits:-1,
        transparent:true, opacity:0.72
      }));
      text += mode === 'body' ? ' · solid · volume ' + quantity(part.volumes[face.body], 'mm³')
        : ' · ' + face.kind + ' · area ' + quantity(face.area, 'mm²');
    }
    if (highlight) {
      highlight.position.copy(mesh.position);
      highlight.renderOrder = 3;
      group.add(highlight);
    }
    write(text);
    draw();
  }

  function measure(point) {
    if (!anchor) {
      clear();
      anchor = point.clone();
      write('Choose a second point · mesh distance is approximate');
    } else {
      const geom = new THREE.BufferGeometry().setFromPoints([anchor,point]);
      const line = new THREE.Line(geom, new THREE.LineBasicMaterial({color:0xbe4722,depthTest:false}));
      line.renderOrder = 4;
      measureLayer.add(line);
      write('Mesh distance ≈ ' + fmt(point.distanceTo(anchor)) + ' mm');
      anchor = null;
    }
    measureLayer.add(dot(point,diagonal/240/camera.zoom,0xd75322));
    draw();
  }
  function stopMeasuring() {
    press(byId('measure'),false);
    canvas.style.cursor = '';
    clear();
  }
  function pick(event) {
    const rect = canvas.getBoundingClientRect();
    const pointer = new THREE.Vector2((event.clientX-rect.left)*2/rect.width-1,1-(event.clientY-rect.top)*2/rect.height);
    ray.setFromCamera(pointer,camera);
    const visible = items.filter(i => i.group.visible);
    const isKept = h => !plane || plane.distanceToPoint(h.point) >= -diagonal * 1e-8;
    const hit = ray.intersectObjects(visible.map(i=>i.mesh),false).find(isKept);
    if (pressed(byId('measure'))) {
      if (hit) measure(hit.point);
      return;
    }
    const mode = pickMode;
    if (mode === 'edge') {
      const limit = 6 * (camera.right - camera.left) / camera.zoom / rect.width;
      ray.params.Line.threshold = limit;
      const edge = ray.intersectObjects(visible.map(i=>i.outline),false).find(h =>
        isKept(h) && (!hit || h.distance < hit.distance + limit || pressed(byId('xray'))));
      if (edge) select(visible.find(i=>i.outline === edge.object),mode,edge);
      else { clear(); write('Pick closer to a visible edge.'); draw(); }
    } else if (hit) select(visible.find(i=>i.mesh === hit.object),mode,hit);
    else { clear(); draw(); }
  }
  let start = null;
  canvas.addEventListener('pointerdown', e => { start = e.button === 0 && e.isPrimary ? [e.clientX,e.clientY] : null; });
  canvas.addEventListener('pointerup', e => {
    if (start && Math.hypot(e.clientX-start[0],e.clientY-start[1]) < 4) pick(e);
    start = null;
  });
  controls.addEventListener('change',draw);
  controls.addEventListener('start',() => document.querySelectorAll('[data-view]').forEach(el=>press(el,false)));
  toggleGroup('view',view);
  byId('show').onclick = () => {
    for (const item of items) item.group.visible = item.check.checked = true;
    clear(); fit();
  };
  byId('fit').onclick = fit;
  function toggleGroup(name, set) {
    const buttons = document.querySelectorAll('[data-' + name + ']');
    for (const button of buttons) button.onclick = () => {
      for (const other of buttons) press(other, other === button);
      set(button.dataset[name]);
    };
  }
  toggleGroup('pick', value => { pickMode = value; stopMeasuring(); draw(); });
  byId('xray').onclick = e => {
    const on = !pressed(e.currentTarget);
    press(e.currentTarget,on);
    for (const {mesh,outline} of items) {
      Object.assign(mesh.material,{transparent:on,opacity:on?0.35:1,depthWrite:!on,needsUpdate:true});
      outline.material.opacity = on ? 0.38 : 0.65;
    }
    draw();
  };
  function resetExplode() {
    byId('explode').value = 0;
    for (const item of items) item.group.position.set(0,0,0);
  }
  byId('measure').onclick = e => {
    if (pressed(e.currentTarget)) stopMeasuring();
    else {
      clear();
      resetExplode();
      press(e.currentTarget,true);
      canvas.style.cursor = 'crosshair';
      write('Choose two surface points · mesh distance is approximate');
    }
    draw();
  };
  byId('compare').onclick = e => {
    resetExplode();
    clear();
    old.visible = !old.visible;
    press(e.currentTarget,old.visible);
    if (old.visible) write('Orange overlay · previous revision');
    fit();
  };
  byId('explode').oninput = e => {
    stopMeasuring();
    old.visible = false;
    press(byId('compare'),false);
    const amount = Number(e.target.value)/100;
    for (const item of items) item.group.position.copy(item.direction).multiplyScalar(diagonal*amount);
    fit();
  };
  function clip() {
    clear();
    const axis = 'XYZ'.indexOf(sectionAxis);
    const active = !!sectionAxis;
    byId('clip').hidden = !active;
    plane = null;
    if (active) {
      const offset = data.size[axis] * Number(byId('clip').value) / 200;
      plane = new THREE.Plane(vec().setComponent(axis,-1),offset);
      write('Cut at ' + 'XYZ'[axis] + ' = ' + fmt(offset + data.origin[axis]) + ' mm');
    }
    renderer.clippingPlanes = plane ? [plane] : [];
    draw();
  }
  toggleGroup('axis', value => { sectionAxis = value; clip(); });
  byId('clip').oninput = clip;
  window.addEventListener('keydown',e => {
    if (e.key === 'Escape') { stopMeasuring(); draw(); }
    if (e.key.toLowerCase() === 'f' && !e.ctrlKey && !e.metaKey && !e.altKey) fit();
  });
  byId('save').onclick = () => {
    const ratio = renderer.getPixelRatio();
    const width = canvas.clientWidth, height = canvas.clientHeight;
    const scale = Math.min(3840/width, 3840/height);
    try {
      renderer.setPixelRatio(1);
      renderer.setSize(Math.round(width*scale),Math.round(height*scale),false);
      scene.background = new THREE.Color(0xf6f8fb);
      renderer.render(scene,camera);
      canvas.toBlob(blob => {
        if (!blob) { write('Unable to encode PNG.'); return; }
        const link = document.createElement('a');
        link.download = 'opencad.png';
        link.href = URL.createObjectURL(blob);
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      },'image/png');
    } finally {
      scene.background = null;
      renderer.setPixelRatio(ratio);
      resize();
    }
  };
  resize();
  view('iso');
  new ResizeObserver(() => { resize(); fit(); }).observe(viewport);
})();
