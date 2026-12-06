// Сетевая карта: логика «напрямую по умолчанию, обход/VPN — только для проблем».
//
// Раскладка детерминированная (базовая ширина 460, масштабируется по width),
// поэтому боксы не наезжают. Связи рисует Canvas (линии + стрелки), вдоль
// активных рёбер бегут точки. Клик по адресату листает его путь, клик по
// VPN — включает/выключает туннель. В preview действия только логируются.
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
  readonly property color deadFill: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.02)

  readonly property var targets: (root.netmap && root.netmap.targets) ? root.netmap.targets : []
  readonly property bool vpnOn: root.netmap ? root.netmap.vpn_on === true : false
  readonly property bool zapretOn: root.netmap ? root.netmap.zapret_active === true : false

  function byPath(name) {
    var out = []
    for (var i = 0; i < root.targets.length; i++) {
      var t = root.targets[i]
      if (String(t.path || "direct") === name) out.push(t)
    }
    return out
  }
  readonly property var directList: root.byPath("direct")
  readonly property var dpiList: root.byPath("dpi")
  readonly property var vpnList: root.byPath("vpn")
  readonly property int blockedCount: {
    for (var i = 0; i < root.targets.length; i++)
      if (root.targets[i].id === "blocked")
        return Number(root.targets[i].count || 0)
    return 0
  }

  function pathColor(p, active) {
    if (p === "dpi") return active ? root.warning : Qt.darker(root.warning, 2.2)
    if (p === "vpn") return active ? root.accent : Qt.darker(root.accent, 2.2)
    return active ? root.foreground : root.dim
  }

  // --- геометрия (design px, база 460) ---------------------------------
  readonly property real baseW: 460
  readonly property real s: width / baseW
  readonly property real boxH: 46
  readonly property real dH: 46 * s

  implicitHeight: 272 * s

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
  function toggleVpn() {
    root.invoke(root.vpnOn ? "vpn.off" : "vpn.on")
    root.note = "preview: VPN " + (root.vpnOn ? "выключить" : "включить")
  }

  // --- рёбра (Canvas) ---------------------------------------------------
  Canvas {
    id: edges
    anchors.fill: parent
    onPaint: {
      var ctx = getContext("2d"); ctx.reset()
      var s = root.s
      function line(x0, y0, x1, y1, col, wdt) {
        ctx.strokeStyle = col; ctx.lineWidth = wdt * s; ctx.lineCap = "round"
        ctx.beginPath(); ctx.moveTo(x0 * s, y0 * s); ctx.lineTo(x1 * s, y1 * s); ctx.stroke()
      }
      function arrow(x0, y0, x1, y1, col) {
        line(x0, y0, x1, y1, col, 1.6)
        var ang = Math.atan2(y1 - y0, x1 - x0), a = 7 * s
        ctx.fillStyle = col; ctx.beginPath()
        ctx.moveTo(x1 * s, y1 * s)
        ctx.lineTo((x1 - Math.cos(ang - 0.5) * 7 / s) * s, (y1 - Math.sin(ang - 0.5) * 7 / s) * s)
        ctx.lineTo((x1 - Math.cos(ang + 0.5) * 7 / s) * s, (y1 - Math.sin(ang + 0.5) * 7 / s) * s)
        ctx.closePath(); ctx.fill()
      }
      var cDirect = root.pathColor("direct", true)
      // основной путь
      arrow(106, 43, 138, 43, cDirect)
      arrow(242, 43, 274, 43, cDirect)
      // ветка «если не работает»: от «Напрямую» вниз и влево, к DPI и VPN
      var cBranch = Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.35)
      line(190, 66, 190, 92, cBranch, 1.2)
      line(190, 92, 58, 92, cBranch, 1.2)
      line(58, 92, 58, 112, cBranch, 1.2)
      line(58, 92, 58, 176, cBranch, 1.2)
      // рёбра к адресатам
      if (root.dpiList.length > 0) arrow(106, 135, 138, 135, root.pathColor("dpi", root.zapretOn))
      if (root.vpnList.length > 0) arrow(106, 199, 138, 199, root.pathColor("vpn", root.vpnOn))
    }
  }
  Connections { target: root; function onWidthChanged() { edges.requestPaint() } }
  Connections { target: root; function onNetmapChanged() { edges.requestPaint() } }
  Component.onCompleted: edges.requestPaint()

  // бегущие точки на активных основных рёбрах
  component Mover: Item {
    id: mv
    property real x0: 0; property real y0: 0
    property real x1: 0; property real y1: 0
    property color col: root.accent
    property real dur: 1500
    width: 8; height: 8
    Rectangle { anchors.centerIn: parent; width: 5 * root.s; height: 5 * root.s;
                radius: width / 2; color: mv.col }
    property real t: 0
    x: (mv.x0 + (mv.x1 - mv.x0) * mv.t) * root.s - width / 2
    y: (mv.y0 + (mv.y1 - mv.y0) * mv.t) * root.s - height / 2
    NumberAnimation on t { from: 0; to: 1; duration: mv.dur; loops: Animation.Infinite; running: mv.visible }
  }
  Mover { x0: 106; y0: 43; x1: 138; y1: 43; col: root.pathColor("direct", true); dur: 1200 }
  Mover { x0: 242; y0: 43; x1: 274; y1: 43; col: root.pathColor("direct", true); dur: 1200 }
  Mover { x0: 106; y0: 135; x1: 138; y1: 135; col: root.pathColor("dpi", true);
          dur: 1400; visible: root.zapretOn && root.dpiList.length > 0 }
  Mover { x0: 106; y0: 199; x1: 138; y1: 199; col: root.pathColor("vpn", true);
          dur: 1400; visible: root.vpnOn && root.vpnList.length > 0 }

  // --- боксы ------------------------------------------------------------
  component Box: Rectangle {
    property string label: ""
    property string sub: ""
    property color tone: root.foreground
    property bool clickable: false
    property bool active: true
    signal tapped()
    radius: Style.cornerRadius > 0 ? Style.space(8) : 0
    color: active ? root.boxFill : root.deadFill
    border.width: 1
    border.color: active ? Qt.rgba(tone.r, tone.g, tone.b, 0.55) : root.hairline
    Column {
      anchors.centerIn: parent
      spacing: Style.space(1)
      Text { anchors.horizontalCenter: parent.horizontalCenter; text: parent.parent.label
             color: parent.parent.active ? parent.parent.tone : root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.body
             font.bold: true; elide: Text.ElideRight }
      Text { anchors.horizontalCenter: parent.horizontalCenter; text: parent.parent.sub
             visible: text !== ""; color: root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.caption
             elide: Text.ElideRight }
    }
    MouseArea { anchors.fill: parent; enabled: parent.clickable; cursorShape: Qt.PointingHandCursor
                onClicked: parent.tapped() }
  }

  Box { x: 10 * root.s; y: 20 * root.s; width: 96 * root.s; height: root.dH
        label: "Ноутбук"; sub: "устройство"; tone: root.foreground }
  Box { x: 138 * root.s; y: 20 * root.s; width: 104 * root.s; height: root.dH
        label: "Напрямую"; sub: "по умолчанию"; tone: root.foreground }
  Box { x: 274 * root.s; y: 20 * root.s; width: 176 * root.s; height: root.dH
        label: "Интернет"; sub: "весь обычный трафик"; tone: root.foreground }

  Text { x: 10 * root.s; y: 74 * root.s; width: 440 * root.s
         text: "TUN перехватывает, но пропускает напрямую"; color: root.dim
         font.family: root.fontFamily; font.pixelSize: Style.font.caption }
  Text { x: 114 * root.s; y: 92 * root.s; text: "если не работает в РФ"; color: root.dim
         font.family: root.fontFamily; font.pixelSize: Style.font.caption }

  Box { x: 10 * root.s; y: 112 * root.s; width: 96 * root.s; height: root.dH
        label: "Обход DPI"; sub: root.zapretOn ? "включён" : "выключен"
        tone: root.warning; active: root.zapretOn }
  Box { x: 10 * root.s; y: 176 * root.s; width: 96 * root.s; height: root.dH
        label: "VPN"; sub: root.vpnOn ? "вкл · выключить" : "выкл · включить"
        tone: root.accent; active: root.vpnOn; clickable: true
        onTapped: root.toggleVpn() }

  // адресаты по путям
  Flow {
    x: 138 * root.s; y: 124 * root.s; width: (baseW - 148) * root.s
    spacing: Style.space(6)
    Repeater {
      model: root.dpiList
      delegate: LineChip { theTarget: modelData }
    }
  }
  Flow {
    x: 138 * root.s; y: 188 * root.s; width: (baseW - 148) * root.s
    spacing: Style.space(6)
    Repeater {
      model: root.vpnList
      delegate: LineChip { theTarget: modelData }
    }
  }

  Text { x: 10 * root.s; y: 234 * root.s; text: "напрямую:"; color: root.dim
         font.family: root.fontFamily; font.pixelSize: Style.font.caption }
  Flow {
    x: 76 * root.s; y: 230 * root.s; width: (baseW - 86) * root.s
    spacing: Style.space(6)
    Repeater {
      model: root.directList
      delegate: LineChip { theTarget: modelData }
    }
  }

  component LineChip: Rectangle {
    id: chip
    property var theTarget: ({})
    property color tone: root.pathColor(String(chip.theTarget.path || "direct"),
                                        String(chip.theTarget.path || "direct") !== "direct"
                                        ? (chip.theTarget.path === "vpn" ? root.vpnOn : root.zapretOn)
                                        : true)
    readonly property string label: String(chip.theTarget.label || chip.theTarget.id || "")
    readonly property int cnt: Number(chip.theTarget.count || 0)
    height: 26 * root.s
    width: chipText.implicitWidth + 18 * root.s
    radius: height / 2
    color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.03)
    border.width: 1; border.color: Qt.rgba(chip.tone.r, chip.tone.g, chip.tone.b, 0.6)
    Text { id: chipText; anchors.centerIn: parent
           text: chip.label + (chip.cnt > 0 ? " · " + chip.cnt + " дом." : "")
           color: chip.tone; font.family: root.fontFamily
           font.pixelSize: Style.font.caption }
    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                onClicked: root.cycleTarget(chip.theTarget) }
  }

  // легенда
  Row {
    x: 10 * root.s; y: 256 * root.s; spacing: Style.space(12)
    Repeater {
      model: [ { p: "direct", t: "напрямую" }, { p: "dpi", t: "обход DPI" }, { p: "vpn", t: "VPN" } ]
      delegate: Row {
        required property var modelData
        spacing: Style.space(5)
        Rectangle { width: 8 * root.s; height: 8 * root.s; radius: width / 2;
                    anchors.verticalCenter: parent.verticalCenter
                    color: modelData.p === "dpi" ? root.warning
                         : modelData.p === "vpn" ? root.accent : root.foreground }
        Text { text: modelData.t; color: root.dim; font.family: root.fontFamily
               font.pixelSize: Style.font.caption; anchors.verticalCenter: parent.verticalCenter }
      }
    }
  }

  Text { x: 10 * root.s; y: 256 * root.s; visible: false } // зарезерв
}
