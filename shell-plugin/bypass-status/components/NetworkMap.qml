// Сетевая карта: «напрямую по умолчанию, обходы — только для проблемных».
//
// Верх — основной путь (Устройство/TUN → Напрямую → Интернет) отдельной полосой.
// Ниже — три авто-обхода с линиями к адресатам: обход DPI, VPN, tg-ws-proxy.
// Раскладка детерминированная (база 460, масштаб по width) — без наложений.
// Вдоль активных рёбер бегут точки. Клик по адресату листает путь, по VPN —
// включает/выключает. В preview действия только логируются.
import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property var netmap: ({})
  property bool preview: false
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color warning: Commons.Color.warning
  property color urgent: Commons.Color.urgent
  property color muted: Commons.Color.muted

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)
  readonly property color hairline: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.14)
  readonly property color boxFill: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.05)
  readonly property color tgwsColor: Qt.rgba(0.36, 0.67, 0.92, 1)

  readonly property var targets: (root.netmap && root.netmap.targets) ? root.netmap.targets : []
  readonly property bool vpnOn: root.netmap ? root.netmap.vpn_on === true : false
  readonly property bool zapretOn: root.netmap ? root.netmap.zapret_active === true : false
  readonly property bool tgwsOn: root.netmap ? root.netmap.tgws_on === true : false

  function byPath(name) {
    var out = []
    for (var i = 0; i < root.targets.length; i++) {
      var t = root.targets[i]
      if (String(t.path || "direct") === name) out.push(t)
    }
    return out
  }
  function targetById(id) {
    for (var i = 0; i < root.targets.length; i++)
      if (root.targets[i].id === id) return root.targets[i]
    return null
  }
  readonly property var dpiList: root.byPath("dpi")
  readonly property var vpnList: root.byPath("vpn")
  readonly property var tgwsList: root.targetById("telegram") ? [root.targetById("telegram")] : []
  readonly property var directList: {
    var out = []
    for (var i = 0; i < root.targets.length; i++) {
      var t = root.targets[i]
      if (String(t.path || "direct") === "direct" && t.id !== "telegram") out.push(t)
    }
    return out
  }
  readonly property int blockedCount: {
    var b = root.targetById("blocked"); return b ? Number(b.count || 0) : 0
  }

  function pathColor(p, active) {
    if (p === "dpi") return active ? root.warning : Qt.darker(root.warning, 2.4)
    if (p === "vpn") return active ? root.accent : Qt.darker(root.accent, 2.4)
    if (p === "tgws") return active ? root.tgwsColor : Qt.darker(root.tgwsColor, 2.4)
    return active ? root.foreground : root.dim
  }

  readonly property real baseW: 460
  readonly property real s: width / baseW
  implicitHeight: 300 * s

  // --- клики -----------------------------------------------------------
  property string note: ""
  function invoke(method, args) {
    if (root.preview) { root.note = "preview: " + method; return }
    Backend.invoke(method, args || {}, function (r, e) { root.note = e ? e : "" });
  }
  function cycleTarget(t) {
    var next = t.path === "direct" ? "dpi" : t.path === "dpi" ? "vpn" : "direct"
    if (t.id === "youtube") root.invoke("youtube.via_vpn", { value: next === "vpn" })
    else if (t.id === "discord") root.invoke("discord.via", { value: next === "vpn" ? "vpn" : "zapret" })
    else if (t.id === "blocked") root.invoke(next === "vpn" ? "refilter.on" : "refilter.off")
    else root.invoke("route.set", { domain: t.domain || t.label, path: next })
    root.note = "preview: " + t.label + " → " + next
  }
  function toggleVpn() { root.invoke(root.vpnOn ? "vpn.off" : "vpn.on") }

  // --- рёбра ------------------------------------------------------------
  Canvas {
    id: edges
    anchors.fill: parent
    onPaint: {
      var ctx = getContext("2d"); ctx.reset()
      var s = root.s
      function seg(x0, y0, x1, y1, col, w) {
        ctx.strokeStyle = col; ctx.lineWidth = w * s; ctx.lineCap = "round"
        ctx.beginPath(); ctx.moveTo(x0 * s, y0 * s); ctx.lineTo(x1 * s, y1 * s); ctx.stroke()
      }
      function arrow(x0, y0, x1, y1, col, w) {
        seg(x0, y0, x1, y1, col, w || 1.8)
        var ang = Math.atan2(y1 - y0, x1 - x0), a = 6.5
        ctx.fillStyle = col; ctx.beginPath()
        ctx.moveTo(x1 * s, y1 * s)
        ctx.lineTo((x1 - Math.cos(ang - 0.5) * a) * s, (y1 - Math.sin(ang - 0.5) * a) * s)
        ctx.lineTo((x1 - Math.cos(ang + 0.5) * a) * s, (y1 - Math.sin(ang + 0.5) * a) * s)
        ctx.closePath(); ctx.fill()
      }
      var cMain = root.pathColor("direct", true)
      arrow(126, 40, 156, 40, cMain, 2)
      arrow(274, 40, 304, 40, cMain, 2)
      // разделитель «обходы»
      seg(8, 88, 452, 88, root.hairline, 1)
      // рёбра от узлов обхода к адресатам
      if (root.dpiList.length) arrow(132, 127, 150, 127, root.pathColor("dpi", root.zapretOn))
      if (root.vpnList.length) arrow(132, 171, 150, 171, root.pathColor("vpn", root.vpnOn))
      arrow(132, 215, 150, 215, root.pathColor("tgws", root.tgwsOn))
    }
  }
  Connections { target: root; function onWidthChanged() { edges.requestPaint() } }
  Connections { target: root; function onNetmapChanged() { edges.requestPaint() } }
  Component.onCompleted: edges.requestPaint()

  component Mover: Item {
    id: mv
    property real x0: 0; property real y0: 0; property real x1: 0; property real y1: 0
    property color col: root.accent; property real dur: 1500
    width: 8; height: 8
    Rectangle { anchors.centerIn: parent; width: 5 * root.s; height: 5 * root.s
                radius: width / 2; color: mv.col }
    property real t: 0
    x: (mv.x0 + (mv.x1 - mv.x0) * mv.t) * root.s - width / 2
    y: (mv.y0 + (mv.y1 - mv.y0) * mv.t) * root.s - height / 2
    NumberAnimation on t { from: 0; to: 1; duration: mv.dur; loops: Animation.Infinite; running: mv.visible }
  }
  Mover { x0: 126; y0: 40; x1: 156; y1: 40; col: root.pathColor("direct", true); dur: 1100 }
  Mover { x0: 274; y0: 40; x1: 304; y1: 40; col: root.pathColor("direct", true); dur: 1100 }
  Mover { x0: 132; y0: 127; x1: 150; y1: 127; col: root.pathColor("dpi", true); dur: 1200; visible: root.zapretOn && root.dpiList.length }
  Mover { x0: 132; y0: 171; x1: 150; y1: 171; col: root.pathColor("vpn", true); dur: 1200; visible: root.vpnOn && root.vpnList.length }
  Mover { x0: 132; y0: 215; x1: 150; y1: 215; col: root.pathColor("tgws", true); dur: 1200; visible: root.tgwsOn }

  // --- узлы -------------------------------------------------------------
  component NodeBox: Rectangle {
    property string label: ""
    property string sub: ""
    property color tone: root.foreground
    property bool active: true
    property bool clickable: false
    signal tapped()
    radius: Style.cornerRadius > 0 ? Style.space(9) : 0
    color: root.boxFill
    border.width: 1
    border.color: active ? Qt.rgba(tone.r, tone.g, tone.b, 0.6) : root.hairline
    Column {
      anchors.centerIn: parent; spacing: Style.space(1)
      Text { anchors.horizontalCenter: parent.horizontalCenter; text: parent.parent.label
             color: parent.parent.active ? parent.parent.tone : root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.body
             font.bold: true; elide: Text.ElideRight; width: parent.parent.width }
      Text { anchors.horizontalCenter: parent.horizontalCenter; text: parent.parent.sub
             visible: text !== ""; color: root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.caption
             elide: Text.ElideRight; width: parent.parent.width }
    }
    MouseArea { anchors.fill: parent; enabled: parent.clickable; cursorShape: Qt.PointingHandCursor
                onClicked: parent.tapped() }
  }

  // основной путь
  NodeBox { x: 8 * root.s; y: 14 * root.s; width: 118 * root.s; height: 52 * root.s
            label: "Устройство"; sub: "TUN · перехват"; tone: root.foreground }
  NodeBox { x: 156 * root.s; y: 14 * root.s; width: 118 * root.s; height: 52 * root.s
            label: "Напрямую"; sub: "по умолчанию"; tone: root.foreground }
  NodeBox { x: 304 * root.s; y: 14 * root.s; width: 148 * root.s; height: 52 * root.s
            label: "Интернет"; sub: "обычный трафик"; tone: root.foreground }

  Text { x: 8 * root.s; y: 72 * root.s; width: 444 * root.s
         text: "TUN пропускает напрямую; обход и VPN — только когда не работает"
         color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption }

  // заголовок обходов
  Text { x: 8 * root.s; y: 90 * root.s; text: "Авто-обходы (по необходимости)"
         color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption }

  // узлы обходов
  NodeBox { x: 8 * root.s; y: 110 * root.s; width: 124 * root.s; height: 34 * root.s
            label: "Обход DPI"; sub: root.zapretOn ? "включён" : "выключен"
            tone: root.warning; active: root.zapretOn }
  NodeBox { x: 8 * root.s; y: 154 * root.s; width: 124 * root.s; height: 34 * root.s
            label: "VPN"; sub: root.vpnOn ? "вкл · выкл" : "выкл · вкл"
            tone: root.accent; active: root.vpnOn; clickable: true; onTapped: root.toggleVpn() }
  NodeBox { x: 8 * root.s; y: 198 * root.s; width: 124 * root.s; height: 34 * root.s
            label: "tg-ws-proxy"; sub: root.tgwsOn ? "включён" : "выключен"
            tone: root.tgwsColor; active: root.tgwsOn }

  component Flow2: Flow {
    spacing: Style.space(6)
    width: (root.baseW - 160) * root.s
  }
  Flow2 { x: 150 * root.s; y: 112 * root.s
    Repeater { model: root.dpiList; delegate: Chip { theTarget: modelData } } }
  Flow2 { x: 150 * root.s; y: 154 * root.s
    Repeater { model: root.vpnList; delegate: Chip { theTarget: modelData } } }
  Flow2 { x: 150 * root.s; y: 200 * root.s
    Repeater { model: root.tgwsList; delegate: Chip { theTarget: modelData } } }

  // напрямую (кроме Telegram — он в tg-ws)
  Text { x: 8 * root.s; y: 242 * root.s; text: "напрямую:"; color: root.dim
         font.family: root.fontFamily; font.pixelSize: Style.font.caption }
  Flow2 { x: 74 * root.s; y: 238 * root.s
    Repeater { model: root.directList; delegate: Chip { theTarget: modelData } } }

  component Chip: Rectangle {
    id: chip
    property var theTarget: ({})
    readonly property string p: String(chip.theTarget.path || "direct")
    readonly property color tone: root.pathColor(chip.p,
      chip.p === "direct" ? true : chip.p === "vpn" ? root.vpnOn
      : chip.p === "dpi" ? root.zapretOn : root.tgwsOn)
    readonly property string label: String(chip.theTarget.label || chip.theTarget.id || "")
    readonly property int cnt: Number(chip.theTarget.count || 0)
    height: 24 * root.s
    width: chipText.implicitWidth + 16 * root.s
    radius: height / 2
    color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.03)
    border.width: 1; border.color: Qt.rgba(chip.tone.r, chip.tone.g, chip.tone.b, 0.6)
    Text { id: chipText; anchors.centerIn: parent
           text: chip.label + (chip.cnt > 0 ? " · " + chip.cnt : "")
           color: chip.tone; font.family: root.fontFamily; font.pixelSize: Style.font.caption }
    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                onClicked: root.cycleTarget(chip.theTarget) }
  }

  Row {
    x: 8 * root.s; y: 270 * root.s; spacing: Style.space(12)
    Repeater {
      model: [ { p: "direct", t: "напрямую" }, { p: "dpi", t: "обход DPI" },
               { p: "vpn", t: "VPN" }, { p: "tgws", t: "tg-ws" } ]
      delegate: Row {
        required property var modelData
        spacing: Style.space(5)
        Rectangle { width: 8 * root.s; height: 8 * root.s; radius: width / 2
                    anchors.verticalCenter: parent.verticalCenter
                    color: root.pathColor(modelData.p, true) }
        Text { text: modelData.t; color: root.dim; font.family: root.fontFamily
               font.pixelSize: Style.font.caption; anchors.verticalCenter: parent.verticalCenter }
      }
    }
  }
}
