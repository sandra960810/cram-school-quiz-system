/* 打卡區地圖（2026-12 使用者要求「打卡的時候要出現地圖，加上打卡時所定位的位置」）
 * 用 Leaflet（static/vendor/leaflet，放在自己網站上）＋OpenStreetMap 圖資。
 * HRMap.make(元素, {campus: {lat, lng, radius, label}（或 campuses: [多個校區]）, points: [{lat, lng, kind: 'in'|'out', label}]})
 *   回傳 {setMe(lat, lng, acc), addPoint(p), fit()}
 */
(function () {
  function css(name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }
  function esc(s) { return String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c])); }

  function make(el, opt) {
    if (!window.L || !el) return null;
    const C = {
      campus: css('--accent', '#5b7a99'), ok: css('--ok', '#2f8a57'), ink: css('--primary', '#1a1a1a'),
      me: '#2b7de9', bad: css('--bad', '#c0392b'),
    };
    const camps = (opt.campuses || [opt.campus]).filter(x => x && x.lat != null);   // 可以打卡的校區（有的員工不只一個）
    const camp = camps[0] || null;
    const map = L.map(el, {scrollWheelZoom: false, attributionControl: true, zoomControl: true});
    map.setView(camp ? [camp.lat, camp.lng] : [25.04, 121.52], camp ? 17 : 12);   // 圓圈算範圍前地圖要先有中心
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
    }).addTo(map);
    const layers = L.featureGroup().addTo(map);
    camps.forEach(camp => {
      L.circle([camp.lat, camp.lng], {radius: camp.radius || 150, color: C.campus, weight: 2, fillColor: C.campus, fillOpacity: .12, dashArray: '6 5'})
        .addTo(layers).bindTooltip('打卡範圍 ' + (camp.radius || 150) + ' 公尺');
      L.circleMarker([camp.lat, camp.lng], {radius: 7, color: '#fff', weight: 2, fillColor: C.campus, fillOpacity: 1})
        .addTo(layers).bindTooltip(esc(camp.label || '校區'), {permanent: true, direction: 'bottom', offset: [0, 8], className: 'hrmap-tip', opacity: .85});
    });
    function addPoint(p) {
      if (p.lat == null || p.lng == null) return;
      const color = p.kind === 'out' ? C.ink : C.ok;
      L.circleMarker([p.lat, p.lng], {radius: 8, color: '#fff', weight: 2.5, fillColor: color, fillOpacity: 1})
        .addTo(layers).bindTooltip(esc(p.label || ''), {direction: 'top', offset: [0, -8]});
    }
    (opt.points || []).forEach(addPoint);
    let me = null, meAcc = null;
    function setMe(lat, lng, acc) {
      if (!me) {
        meAcc = L.circle([lat, lng], {radius: acc || 0, color: C.me, weight: 1, fillColor: C.me, fillOpacity: .12}).addTo(map);
        me = L.circleMarker([lat, lng], {radius: 8, color: '#fff', weight: 3, fillColor: C.me, fillOpacity: 1}).addTo(map)
          .bindTooltip('你現在的位置', {direction: 'top', offset: [0, -8]});
      } else {
        me.setLatLng([lat, lng]); meAcc.setLatLng([lat, lng]); meAcc.setRadius(acc || 0);
      }
      fit();
    }
    function fit() {
      const b = L.latLngBounds([]);
      if (camps.length > 1 && me) {     // 多個校區隔很遠：只看離你最近的那個校區和你自己，不然地圖會縮到看不清楚
        const p = me.getLatLng();
        const near = camps.slice().sort((a, z) => dist(p.lat, p.lng, a.lat, a.lng) - dist(p.lat, p.lng, z.lat, z.lng))[0];
        b.extend(L.latLng(near.lat, near.lng).toBounds((near.radius || 150) * 2));
      } else {
        layers.eachLayer(l => b.extend(l.getBounds ? l.getBounds() : l.getLatLng()));
      }
      if (me) b.extend(me.getLatLng());
      if (b.isValid()) map.fitBounds(b, {padding: [28, 28], maxZoom: 18});
      else map.setView([25.04, 121.52], 12);
    }
    fit();
    // 地圖剛顯示（從隱藏變看得到）時重新算大小
    setTimeout(() => { map.invalidateSize(); fit(); }, 60);
    return {map, setMe, addPoint, fit, refresh() { map.invalidateSize(); fit(); }};
  }

  // 兩點距離（公尺），和伺服器 staff_hr.distance_m 同一個算法
  function dist(lat1, lng1, lat2, lng2) {
    const R = 6371000, r = Math.PI / 180;
    const a = Math.sin((lat2 - lat1) * r / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin((lng2 - lng1) * r / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(a));
  }

  window.HRMap = {make, dist};
})();
