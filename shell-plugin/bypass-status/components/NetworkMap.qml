// Сетевая карта в духе Windows-версии: слева «Интернет», по центру полосы
// (Напрямую / Через обход DPI / Через VPN / tg-ws-proxy) с кнопкой-тумблером и
// метриками, справа — «Куда идёт трафик» (адресаты со статусом), снизу TUN.
// Раскладка детерминированная (база 640, масштаб по width) — без наложений.
// Вдоль активных связей бегут точки. Клик по тумблеру включает/выключает ветку,
// клик по адресату листает его путь; в preview действия только логируются.
import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property var netmap: ({})
  property var traffic: ({})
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
  readonly property color directColor: Qt.rgba(0.45, 0.78, 0.5, 1)
  function laneActive(i) {
    if (i === 0) return true
    if (i === 1) return root.zapretOn
    if (i === 2) return root.vpnOn
    return root.tgwsOn
  }

  readonly property var targets: (root.netmap && root.netmap.targets) ? root.netmap.targets : []
  readonly property bool vpnOn: root.netmap ? root.netmap.vpn_on === true : false
  readonly property bool zapretOn: root.netmap ? root.netmap.zapret_active === true : false
  readonly property bool tgwsOn: root.netmap ? root.netmap.tgws_on === true : false

  function byPath(name, skipTgws) {
    var out = []
    for (var i = 0; i < root.targets.length; i++) {
      var t = root.targets[i]
      if (skipTgws && t.id === "telegram") continue
      if (String(t.path || "direct") === name) out.push(t)
    }
    return out
  }
  function targetById(id) {
    for (var i = 0; i < root.targets.length; i++)
      if (root.targets[i].id === id) return root.targets[i]
    return null
  }
  readonly property var directList: root.byPath("direct", true)
  readonly property var dpiList: root.byPath("dpi", false)
  readonly property var vpnList: root.byPath("vpn", false)
  readonly property var tgwsList: {
    var tg = root.targetById("telegram")
    return tg ? [tg] : []
  }
  function countOf(list) {
    var n = 0
    for (var i = 0; i < list.length; i++)
      n += Number(list[i].count || 1)
    return n
  }
  function fmtRate(v) {
    var n = Number(v || 0)
    if (!isFinite(n)) n = 0
    if (n >= 1048576) return (n / 1048576).toFixed(1) + " МиБ/с"
    return Math.round(n / 1024) + " КиБ/с"
  }

  function pathColor(p, active) {
    if (!active) return root.dim
    if (p === "dpi") return root.warning
    if (p === "vpn") return root.accent
    if (p === "tgws") return root.tgwsColor
    return root.directColor
  }

  readonly property real baseW: 640
  readonly property real s: width / baseW
  implicitHeight: 360 * s

  // --- действия --------------------------------------------------------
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
    root.note = "клик: " + t.label + " → " + next
  }
  function toggleZapret() { root.invoke(root.zapretOn ? "zapret.stop" : "zapret.start") }
  function toggleVpn() { root.invoke(root.vpnOn ? "vpn.off" : "vpn.on") }
  function toggleTgws() { root.invoke("tgws.restart"); root.note = "tg-ws-proxy: перезапуск" }

  // --- связи (Canvas) --------------------------------------------------
  readonly property real rowH: 62
  readonly property real rowGap: 8
  readonly property real laneTop: 8
  function rowCenter(i) { return (root.laneTop + i * (root.rowH + root.rowGap) + root.rowH / 2) }
  Canvas {
    id: edges
    anchors.fill: parent
    onPaint: {
      var ctx = getContext("2d"); ctx.reset(); var s = root.s
      function dash(x0, y0, x1, y1, col) {
        ctx.strokeStyle = col; ctx.lineWidth = 1.2 * s; ctx.setLineDash([4 * s, 4 * s])
        ctx.beginPath(); ctx.moveTo(x0 * s, y0 * s); ctx.lineTo(x1 * s, y1 * s); ctx.stroke()
        ctx.setLineDash([])
      }
      function arrow(x0, y0, x1, y1, col) {
        ctx.strokeStyle = col; ctx.lineWidth = 1.4 * s; ctx.beginPath()
        ctx.moveTo(x0 * s, y0 * s); ctx.lineTo(x1 * s, y1 * s); ctx.stroke()
        var ang = Math.atan2(y1 - y0, x1 - x0), a = 6
        ctx.fillStyle = col; ctx.beginPath()
        ctx.moveTo(x1 * s, y1 * s)
        ctx.lineTo((x1 - Math.cos(ang - 0.5) * a) * s, (y1 - Math.sin(ang - 0.5) * a) * s)
        ctx.lineTo((x1 - Math.cos(ang + 0.5) * a) * s, (y1 - Math.sin(ang + 0.5) * a) * s)
        ctx.closePath(); ctx.fill()
      }
      var spine = Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.35)
      // вертикальная «шина» от WAN к полосам
      dash(158, root.rowCenter(0), 158, root.rowCenter(3), spine)
      for (var i = 0; i < 4; i++) {
        dash(158, root.rowCenter(i), 176, root.rowCenter(i), spine) // к тумблеру
        var col = i === 0 ? root.pathColor("direct", true)
                : i === 1 ? root.pathColor("dpi", root.zapretOn)
                : i === 2 ? root.pathColor("vpn", root.vpnOn)
                : root.pathColor("tgws", root.tgwsOn)
        arrow(450, root.rowCenter(i), 458, root.rowCenter(i), col) // узел → адресаты
        arrow(292, root.rowCenter(i), 300, root.rowCenter(i), col) // тумблер → узел
      }
      // TUN
      dash(158, root.rowCenter(3), 158, 348, spine)
    }
  }
  Connections { target: root; function onWidthChanged() { edges.requestPaint() } }
  Connections { target: root; function onNetmapChanged() { edges.requestPaint() } }
  Component.onCompleted: edges.requestPaint()

  component Mover: Item {
    id: mv
    property real x0: 0; property real y0: 0; property real x1: 0; property real y1: 0
    property color col: root.accent; property real dur: 1400
    width: 10; height: 10
    Rectangle { anchors.centerIn: parent; width: 6 * root.s; height: 6 * root.s
                radius: width / 2; color: mv.col }
    property real t: 0
    x: (mv.x0 + (mv.x1 - mv.x0) * mv.t) * root.s - width / 2
    y: (mv.y0 + (mv.y1 - mv.y0) * mv.t) * root.s - height / 2
    NumberAnimation on t { from: 0; to: 1; duration: mv.dur; loops: Animation.Infinite; running: mv.visible }
  }

  // --- WAN -------------------------------------------------------------
  Rectangle {
    id: wan
    x: 8 * root.s; y: 8 * root.s
    width: 150 * root.s; height: (root.rowH * 4 + root.rowGap * 3) * root.s
    radius: Style.cornerRadius > 0 ? Style.space(10) : 0
    color: root.boxFill; border.width: 1
    border.color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.25)
    Column {
      anchors.left: parent.left; anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.margins: Style.space(12); spacing: Style.space(4)
      Row { spacing: Style.space(6)
        Rectangle { width: 8 * root.s; height: 8 * root.s; radius: width / 2
                    anchors.verticalCenter: parent.verticalCenter; color: root.accent }
        Text { text: "Интернет"; color: root.foreground; font.bold: true
               font.family: root.fontFamily; font.pixelSize: Style.font.body
               anchors.verticalCenter: parent.verticalCenter }
      }
      Text { width: parent.width; text: "маршрут по умолчанию"; color: root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.caption }
      Text { width: parent.width; text: root.vpnOn ? "TUN активен" : "TUN выключен"
             color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption }
    }
  }

  // --- полосы ----------------------------------------------------------
  component Lane: Item {
    id: lane
    property int idx: 0
    property string chipLabel: ""
    property string title: ""
    property string metric: ""
    property color tone: root.foreground
    property bool on: true
    property bool chipEnabled: true
    property var targetsList: []
    signal chipTapped()
    signal targetTapped(var t)
    y: (root.laneTop + idx * (root.rowH + root.rowGap)) * root.s
    width: root.width; height: root.rowH * root.s

    // тумблер
    Rectangle {
      id: chip
      x: 176 * root.s; y: (root.rowH * root.s - height) / 2
      width: 116 * root.s; height: 30 * root.s
      radius: height / 2
      color: lane.on ? Qt.rgba(lane.tone.r, lane.tone.g, lane.tone.b, 0.16)
                    : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.04)
      border.width: 1
      border.color: lane.on ? Qt.rgba(lane.tone.r, lane.tone.g, lane.tone.b, 0.6) : root.hairline
      Text { anchors.centerIn: parent; width: parent.width - 8 * root.s
             text: lane.chipLabel; color: lane.on ? lane.tone : root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.caption
             elide: Text.ElideRight; horizontalAlignment: Text.AlignHCenter }
      MouseArea { anchors.fill: parent; enabled: lane.chipEnabled; cursorShape: Qt.PointingHandCursor
                  onClicked: lane.chipTapped() }
    }

    // узел полосы
    Rectangle {
      x: 300 * root.s; y: 0; width: 150 * root.s; height: root.rowH * root.s
      radius: Style.cornerRadius > 0 ? Style.space(9) : 0
      color: root.boxFill
      border.width: 1
      border.color: lane.on ? Qt.rgba(lane.tone.r, lane.tone.g, lane.tone.b, 0.6) : root.hairline
      Column {
        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
        anchors.margins: Style.space(9); spacing: Style.space(2)
        Row { width: parent.width; spacing: Style.space(6)
          Rectangle { width: 8 * root.s; height: 8 * root.s; radius: width / 2
                      anchors.verticalCenter: parent.verticalCenter
                      color: lane.on ? lane.tone : root.dim }
          Text { text: lane.title; color: lane.on ? root.foreground : root.dim
                 font.bold: true; font.family: root.fontFamily; font.pixelSize: Style.font.bodySmall
                 anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight
                 width: parent.width - 20 * root.s }
        }
        Text { width: parent.width; text: lane.metric; color: root.dim
               font.family: root.fontFamily; font.pixelSize: Style.font.caption
               elide: Text.ElideRight }
      }
    }

    // адресаты
    Rectangle {
      x: 458 * root.s; y: 0; width: (root.baseW - 466) * root.s; height: root.rowH * root.s
      radius: Style.cornerRadius > 0 ? Style.space(9) : 0
      color: root.boxFill
      border.width: 1; border.color: root.hairline
      Column {
        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
        anchors.margins: Style.space(9); spacing: Style.space(2)
        Repeater {
          model: lane.targetsList
          delegate: Row {
            required property var modelData
            spacing: Style.space(6)
            Rectangle { width: 7 * root.s; height: 7 * root.s; radius: width / 2
                        anchors.verticalCenter: parent.verticalCenter
                        color: root.pathColor(String(modelData.path || "direct"),
                                 modelData.path === "vpn" ? root.vpnOn
                                 : modelData.path === "dpi" ? root.zapretOn
                                 : modelData.path === "tgws" ? root.tgwsOn : true) }
            Text { text: String(modelData.label || modelData.id || "")
                     + (Number(modelData.count || 0) > 0 ? " · " + Number(modelData.count) : "")
                   color: lane.on ? root.foreground : root.dim; font.family: root.fontFamily
                   font.pixelSize: Style.font.caption
                   anchors.verticalCenter: parent.verticalCenter
                   elide: Text.ElideRight; width: (root.baseW - 486) * root.s }
          }
        }
        Text { visible: lane.targetsList.length === 0; text: "—"; color: root.dim
               font.family: root.fontFamily; font.pixelSize: Style.font.caption }
      }
      MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                  onClicked: if (lane.targetsList.length) lane.targetTapped(lane.targetsList[0]) }
    }
  }

  Lane { idx: 0; title: "Напрямую"; chipLabel: "Прямой путь"; chipEnabled: false
         tone: root.directColor; on: true; targetsList: root.directList
         metric: "↓ " + root.fmtRate(root.traffic.rx) + "  ↑ " + root.fmtRate(root.traffic.tx) }
  Lane { idx: 1; title: "Через обход DPI"
         chipLabel: root.zapretOn ? "Выключить обход" : "Включить обход"
         tone: root.warning; on: root.zapretOn; targetsList: root.dpiList
         metric: "доменов: " + root.countOf(root.dpiList)
         onChipTapped: root.toggleZapret() }
  Lane { idx: 2; title: "Через VPN"
         chipLabel: root.vpnOn ? "Отключить VPN" : "Подключить VPN"
         tone: root.accent; on: root.vpnOn; targetsList: root.vpnList
         metric: "доменов: " + root.countOf(root.vpnList)
         onChipTapped: root.toggleVpn() }
  Lane { idx: 3; title: "tg-ws-proxy"
         chipLabel: root.tgwsOn ? "Выключить" : "Включить tg-ws-proxy"
         tone: root.tgwsColor; on: root.tgwsOn; targetsList: root.tgwsList
         metric: "локальный мост"
         onChipTapped: root.toggleTgws() }

  // --- TUN -------------------------------------------------------------
  Rectangle {
    id: tunRow
    x: 176 * root.s; y: (root.laneTop + 4 * (root.rowH + root.rowGap)) * root.s
    width: (root.baseW - 184) * root.s; height: 40 * root.s
    radius: Style.cornerRadius > 0 ? Style.space(9) : 0
    color: root.boxFill; border.width: 1; border.color: root.hairline
    Row {
      anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
      anchors.margins: Style.space(10); spacing: Style.space(8)
      Rectangle { width: 8 * root.s; height: 8 * root.s; radius: width / 2
                  anchors.verticalCenter: parent.verticalCenter
                  color: root.vpnOn ? root.accent : root.dim }
      Text { text: "TUN"; color: root.foreground; font.bold: true
             font.family: root.fontFamily; font.pixelSize: Style.font.bodySmall
             anchors.verticalCenter: parent.verticalCenter }
      Text { text: root.vpnOn ? " · включён" : " · выключен"; color: root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.caption
             anchors.verticalCenter: parent.verticalCenter }
      Text { text: "TUN выключает zapret"; color: root.dim
             font.family: root.fontFamily; font.pixelSize: Style.font.caption
             anchors.verticalCenter: parent.verticalCenter }
    }
  }

  // бегущие точки по активным полосам: WAN → тумблер → узел → адресаты
  Mover { x0: 156; y0: root.rowCenter(0); x1: 456; y1: root.rowCenter(0)
          col: root.pathColor("direct", true); dur: 1300 }
  Mover { x0: 156; y0: root.rowCenter(1); x1: 456; y1: root.rowCenter(1)
          col: root.pathColor("dpi", root.zapretOn); dur: 1400
          visible: root.zapretOn && root.dpiList.length > 0 }
  Mover { x0: 156; y0: root.rowCenter(2); x1: 456; y1: root.rowCenter(2)
          col: root.pathColor("vpn", root.vpnOn); dur: 1400
          visible: root.vpnOn && root.vpnList.length > 0 }
  Mover { x0: 156; y0: root.rowCenter(3); x1: 456; y1: root.rowCenter(3)
          col: root.pathColor("tgws", root.tgwsOn); dur: 1400
          visible: root.tgwsOn && root.tgwsList.length > 0 }

  Text { x: 8 * root.s; y: 352 * root.s; text: root.note; color: root.dim
         visible: text !== ""; font.family: root.fontFamily; font.pixelSize: Style.font.caption }
}
