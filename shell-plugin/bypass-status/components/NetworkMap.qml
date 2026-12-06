// «Путь трафика» — основной экран управления на Главной (план 10.2, G1).
//
// Схема: Интернет → TUN → {Напрямую, Обход DPI, VPN} → адресаты. Каждый
// адресат нарисован боксом со своей подписью и второй строкой «где идёт»;
// цвет рамки и подписи — путь. Схема крупная, с собственным заголовком и
// легендой, поэтому это не содержимое Card, а самостоятельная карточка.
//
// Интерактив:
//   * клик по адресату листает его путь (YouTube/Discord: DPI↔VPN,
//     Telegram: direct↔DPI↔VPN, заблокированные и свои домены: direct↔VPN);
//   * клик по узлу TUN включает/выключает VPN (`vpn.on`/`vpn.off`).
// В preview клики только меняют локальную подсветку и пишут строку — ни
// агент, ни сеть не трогаются. Остальные действия — Backend.invoke:
// `youtube.via_vpn`, `discord.via`, `telegram.mode`, `refilter.on/off`,
// `route.set`/`route.unset`.
//
// Линии рисует Canvas, узлы — Rectangle/Text: текст чёткий, тема перекрашивает
// всё через foreground/accent/warning. «Бегущие» точки — единственная
// анимация, при Style.reduceMotion она выключена.
pragma ComponentBehavior: Bound

import QtQuick
import qs.Commons
import qs.Commons as Commons

Rectangle {
  id: root

  // Снимок: {nodes, edges, targets, paths, vpn_on, zapret_active}.
  property var netmap: ({})
  // Демо: клики не зовут Backend.
  property bool preview: false

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color warning: Commons.Color.warning
  property color urgent: Commons.Color.urgent
  property color muted: Commons.Color.muted

  // Локальные подмены поверх снапшота: id адресата → путь; TUN вкл/выкл.
  property var overrides: ({})
  property var vpnOverride: null
  property string busyId: ""
  property string note: ""

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)
  readonly property color cardFill: Qt.rgba(root.foreground.r, root.foreground.g,
                                            root.foreground.b, 0.05)
  readonly property color hairline: Qt.rgba(root.foreground.r, root.foreground.g,
                                            root.foreground.b, 0.12)
  readonly property color hoverFill: Style.hoverFillFor(root.foreground, root.accent)

  readonly property var nodes: (root.netmap && root.netmap.nodes) ? root.netmap.nodes : []
  readonly property var targets: (root.netmap && root.netmap.targets) ? root.netmap.targets : []
  readonly property bool snapshotVpnOn: root.netmap ? root.netmap.vpn_on === true : false
  readonly property bool vpnOn: root.vpnOverride === true ? true
    : (root.vpnOverride === false ? false : root.snapshotVpnOn)
  readonly property bool zapretOn: root.netmap ? root.netmap.zapret_active === true : false

  // --- геометрия --------------------------------------------------------
  readonly property real pad: Style.space(12)
  readonly property real wanW: Style.space(68)
  readonly property real tunW: Style.space(68)
  readonly property real branchW: Style.space(84)
  readonly property real gapA: Style.space(14)
  readonly property real gapB: Style.space(16)
  readonly property real gapC: Style.space(20)
  readonly property real nodeH: Math.max(Style.space(36),
    Style.font.bodySmall + Style.font.caption + Style.space(14))
  readonly property real rowH: Math.max(Style.space(36),
    Style.font.bodySmall + Style.font.caption + Style.space(14))
  readonly property real rowGap: Style.space(8)

  readonly property real tunX: root.wanW + root.gapA
  readonly property real branchX: root.tunX + root.tunW + root.gapB
  readonly property real targetW: Math.max(Style.space(90),
    map.width - (root.branchX + root.branchW + root.gapC))
  readonly property real targetX: Math.max(root.branchX + root.branchW + root.gapC,
    map.width - root.targetW)

  readonly property int targetCount: root.targets.length
  readonly property real targetAreaH: Math.max(Style.space(100),
    root.targetCount * root.rowH + Math.max(0, root.targetCount - 1) * root.rowGap)
  readonly property real branchesH: root.nodeH * 3 + Style.space(10) * 2
  readonly property real mapH: Math.max(root.targetAreaH, root.branchesH, Style.space(150))

  implicitWidth: Style.space(320)
  implicitHeight: body.implicitHeight + root.pad * 2
  radius: Style.cornerRadius > 0 ? Style.space(12) : 0
  color: root.cardFill
  border.width: 1
  border.color: root.hairline

  // --- модель -----------------------------------------------------------
  function normalizePath(value) {
    var text = String(value || "").toLowerCase()
    if (text === "proxy" || text === "vpn" || text === "tunnel" || text === "tun") return "vpn"
    if (text === "zapret" || text === "dpi" || text === "bypass") return "dpi"
    return "direct"
  }

  function pathColor(path) {
    if (path === "dpi") return root.warning
    if (path === "vpn") return root.accent
    return root.foreground
  }

  function pathLabel(path) {
    if (path === "dpi") return "через обход DPI"
    if (path === "vpn") return "через VPN"
    return "напрямую"
  }

  function pathShort(path) {
    if (path === "dpi") return "DPI"
    if (path === "vpn") return "VPN"
    return "direct"
  }

  function pathActive(path) {
    if (path === "dpi") return root.zapretOn
    if (path === "vpn") return root.vpnOn
    return true
  }

  function nodeFor(kind, id) {
    for (var i = 0; i < root.nodes.length; i++) {
      var node = root.nodes[i]
      if (!node) continue
      if (String(node.kind || "") === kind || String(node.id || "") === id) return node
    }
    return null
  }

  function nodeLabel(kind, id, fallback) {
    var node = root.nodeFor(kind, id)
    var label = node ? String(node.label || "") : ""
    return label !== "" ? label : fallback
  }

  function nodeDetail(kind, id, fallback) {
    var node = root.nodeFor(kind, id)
    var detail = node ? String(node.detail || "") : ""
    return detail !== "" ? detail : fallback
  }

  function targetCenterY(index) {
    var total = root.targetCount * root.rowH
      + Math.max(0, root.targetCount - 1) * root.rowGap
    var top = Math.max(0, (root.mapH - total) / 2)
    return top + index * (root.rowH + root.rowGap) + root.rowH / 2
  }

  function branchCenterY(index) {
    var total = root.nodeH * 3 + Style.space(10) * 2
    var top = Math.max(0, (root.mapH - total) / 2)
    return top + index * (root.nodeH + Style.space(10)) + root.nodeH / 2
  }

  function overridePath(id) {
    var value = root.overrides ? root.overrides[String(id)] : undefined
    return value === undefined ? "" : String(value)
  }

  readonly property var targetsModel: root.buildTargets()
  readonly property var branchesModel: root.buildBranches()

  function buildTargets() {
    var out = []
    for (var i = 0; i < root.targets.length; i++) {
      var item = root.targets[i] || {}
      var id = String(item.id || ("target-" + i))
      var override = root.overridePath(id)
      var path = override !== "" ? override : root.normalizePath(item.path)
      out.push({
        id: id,
        label: String(item.label || item.domain || "маршрут"),
        domain: String(item.domain || ""),
        path: path,
        active: root.pathActive(path),
        color: root.pathColor(path),
        pathText: root.pathLabel(path),
        y: root.targetCenterY(i)
      })
    }
    return out
  }

  function buildBranches() {
    var order = ["direct", "dpi", "vpn"]
    var kinds = ["direct", "zapret", "vpn"]
    var fallback = ["Напрямую", "Обход DPI", "VPN"]
    var out = []
    for (var oi = 0; oi < order.length; oi++) {
      var path = order[oi]
      var count = 0
      for (var i = 0; i < root.targetsModel.length; i++) {
        if (root.targetsModel[i].path === path) count += 1
      }
      out.push({
        path: path,
        y: root.branchCenterY(oi),
        label: root.nodeLabel(kinds[oi], path, fallback[oi]),
        count: count,
        countText: count > 0 ? (count + " " + (count === 1 ? "адресат" : "адресата")) : "не используется",
        active: root.pathActive(path),
        color: root.pathColor(path)
      })
    }
    return out
  }

  function branchYFor(path) {
    for (var i = 0; i < root.branchesModel.length; i++) {
      if (root.branchesModel[i].path === path) return root.branchesModel[i].y
    }
    return root.mapH / 2
  }

  function edgeList() {
    var edges = []
    var cy = root.mapH / 2
    edges.push({ x1: root.wanW, y1: cy, x2: root.tunX, y2: cy,
                 active: true, color: root.foreground, width: 1.4 })
    for (var i = 0; i < root.branchesModel.length; i++) {
      var branch = root.branchesModel[i]
      edges.push({ x1: root.tunX + root.tunW, y1: cy,
                   x2: root.branchX, y2: branch.y,
                   active: branch.active && branch.count > 0,
                   color: branch.color, width: branch.count > 0 ? 1.6 : 1.0 })
    }
    for (var t = 0; t < root.targetsModel.length; t++) {
      var target = root.targetsModel[t]
      edges.push({ x1: root.branchX + root.branchW, y1: root.branchYFor(target.path),
                   x2: root.targetX, y2: target.y,
                   active: target.active, color: target.color,
                   width: target.active ? 1.4 : 1.0 })
    }
    return edges
  }

  function cssColor(value, alpha) {
    var a = alpha === undefined ? value.a : alpha
    return "rgba(" + Math.round(value.r * 255) + "," + Math.round(value.g * 255) + ","
      + Math.round(value.b * 255) + "," + a + ")"
  }

  // Точка на кубической кривой: P0 → (midX,y1) → (midX,y2) → P3.
  function edgePoint(edge, t) {
    var mt = 1 - t
    var midX = (edge.x1 + edge.x2) / 2
    return {
      x: mt * mt * mt * edge.x1 + 3 * mt * mt * t * midX
        + 3 * mt * t * t * midX + t * t * t * edge.x2,
      y: mt * mt * mt * edge.y1 + 3 * mt * mt * t * edge.y1
        + 3 * mt * t * t * edge.y2 + t * t * t * edge.y2
    }
  }

  // --- интерактив -------------------------------------------------------
  // Какой сеттер у адресата: спецметоды сервиса или доменный route.set.
  function actionFor(item) {
    var id = String(item.id || "")
    if (id === "youtube") return "youtube"
    if (id === "discord") return "discord"
    if (id === "telegram") return "telegram"
    if (id === "blocked") return "blocked"
    if (String(item.domain || "") !== "") return "route"
    return ""
  }

  function cycleFor(kind) {
    if (kind === "youtube" || kind === "discord") return ["dpi", "vpn"]
    if (kind === "telegram") return ["direct", "dpi", "vpn"]
    return ["direct", "vpn"]
  }

  function setOverride(id, path) {
    var map = {}
    for (var key in root.overrides) map[key] = root.overrides[key]
    map[String(id)] = String(path)
    root.overrides = map
  }

  function dropOverride(id) {
    var map = {}
    for (var key in root.overrides) {
      if (key !== String(id)) map[key] = root.overrides[key]
    }
    root.overrides = map
  }

  function invokePath(kind, domain, path, done) {
    var method = ""
    var params = {}
    if (kind === "youtube") {
      method = "youtube.via_vpn"
      params = { value: path === "vpn" }
    } else if (kind === "discord") {
      method = "discord.via"
      params = { via: path === "vpn" ? "vpn" : "zapret" }
    } else if (kind === "telegram") {
      method = "telegram.mode"
      params = { mode: path === "direct" ? "direct" : (path === "dpi" ? "auto" : "proxy") }
    } else if (kind === "blocked") {
      method = path === "vpn" ? "refilter.on" : "refilter.off"
    } else if (kind === "route" && domain !== "") {
      if (path === "vpn") {
        method = "route.set"
        params = { domain: domain, path: "proxy", reason: "панель" }
      } else {
        method = "route.unset"
        params = { domain: domain }
      }
    }
    if (method === "") return 0
    return Backend.invoke(method, params, function(result, error) {
      if (error) {
        done(error, false, method)
        return
      }
      if (result && result.ok === false) {
        done(String(result.error || "действие не выполнено"), false, method)
        return
      }
      done("", true, method)
    })
  }

  function cycleTarget(item) {
    if (root.busyId !== "") return
    var kind = root.actionFor(item)
    if (kind === "") {
      root.note = "путь «" + item.label + "» меняется настройкой, не здесь"
      return
    }
    var cycle = root.cycleFor(kind)
    var index = cycle.indexOf(item.path)
    var next = cycle[(index + 1) % cycle.length]
    root.note = ""
    root.setOverride(item.id, next)
    root.busyId = item.id
    if (root.preview) {
      root.busyId = ""
      root.note = "демо: " + item.label + " → " + root.pathLabel(next)
      return
    }
    root.invokePath(kind, item.domain, next, function(failure, ok, method) {
      root.busyId = ""
      if (!ok) {
        root.dropOverride(item.id)
        root.note = failure
        return
      }
      root.note = item.label + " → " + root.pathLabel(next) + " (" + method + ")"
    })
  }

  function toggleVpn() {
    if (root.busyId !== "") return
    var next = !root.vpnOn
    root.note = ""
    root.vpnOverride = next
    root.busyId = "vpn"
    if (root.preview) {
      root.busyId = ""
      root.note = next ? "демо: VPN включён" : "демо: VPN выключен"
      return
    }
    Backend.invoke(next ? "vpn.on" : "vpn.off", {}, function(result, error) {
      root.busyId = ""
      if (error) {
        root.vpnOverride = null
        root.note = error
        return
      }
      if (result && result.ok === false) {
        root.vpnOverride = null
        root.note = String(result.error || "VPN не переключился")
        return
      }
      root.note = next ? "VPN: команда включения" : "VPN: команда отключения"
    })
  }

  // Новый снапшот — источник истины; локальные подмены снимаются.
  onNetmapChanged: {
    root.overrides = ({})
    root.vpnOverride = null
  }

  // --- анимация «бегущих» точек ----------------------------------------
  property real phase: 0

  NumberAnimation on phase {
    from: 0
    to: 1
    duration: Math.max(1, Style.duration(3200))
    loops: Animation.Infinite
    running: root.visible && !Style.reduceMotion
  }

  onPhaseChanged: mapCanvas.requestPaint()
  onWidthChanged: mapCanvas.requestPaint()
  onHeightChanged: mapCanvas.requestPaint()
  onTargetsModelChanged: mapCanvas.requestPaint()
  onBranchesModelChanged: mapCanvas.requestPaint()
  onVisibleChanged: if (root.visible) mapCanvas.requestPaint()

  // --- разметка ---------------------------------------------------------
  Column {
    id: body
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    anchors.margins: root.pad
    spacing: Style.space(8)

    Row {
      id: head
      width: parent.width
      spacing: Style.space(8)

      Text {
        id: headGlyph
        text: "⇄"
        textFormat: Text.PlainText
        color: root.accent
        font.family: root.fontFamily
        font.pixelSize: Style.font.iconLarge
        anchors.verticalCenter: parent.verticalCenter
      }

      Text {
        id: headTitle
        width: Math.max(0, head.width - headGlyph.implicitWidth - headHint.implicitWidth
                          - head.spacing * 2)
        text: "Путь трафика"
        textFormat: Text.PlainText
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.title
        font.bold: true
        elide: Text.ElideRight
        anchors.verticalCenter: parent.verticalCenter
      }

      Text {
        id: headHint
        text: "клик — сменить путь"
        textFormat: Text.PlainText
        color: root.muted
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        anchors.verticalCenter: parent.verticalCenter
      }
    }

    Item {
      id: map
      width: parent.width
      height: root.mapH

      Canvas {
        id: mapCanvas
        anchors.fill: parent
        onPaint: {
          var ctx = getContext("2d")
          ctx.reset()
          if (width <= 0 || height <= 0) return

          var edges = root.edgeList()
          ctx.lineCap = "round"
          for (var i = 0; i < edges.length; i++) {
            var edge = edges[i]
            var midX = (edge.x1 + edge.x2) / 2
            ctx.beginPath()
            ctx.moveTo(edge.x1, edge.y1)
            ctx.bezierCurveTo(midX, edge.y1, midX, edge.y2, edge.x2, edge.y2)
            ctx.strokeStyle = root.cssColor(edge.color, edge.active ? 0.75 : 0.2)
            ctx.lineWidth = edge.width
            ctx.stroke()
          }

          if (!root.visible || Style.reduceMotion) return
          for (var e = 0; e < edges.length; e++) {
            if (!edges[e].active) continue
            for (var k = 0; k < 2; k++) {
              var t = (root.phase + k * 0.5) % 1
              var point = root.edgePoint(edges[e], t)
              ctx.beginPath()
              ctx.arc(point.x, point.y, 1.8, 0, Math.PI * 2)
              ctx.fillStyle = root.cssColor(edges[e].color, 0.95)
              ctx.fill()
            }
          }
        }
      }

      // Интернет.
      Rectangle {
        id: wanNode
        x: 0
        y: (root.mapH - height) / 2
        width: root.wanW
        height: root.nodeH
        radius: Style.cornerRadius > 0 ? Style.space(8) : 0
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.05)
        border.width: 1
        border.color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.25)

        Text {
          anchors.centerIn: parent
          width: parent.width - Style.space(8)
          text: root.nodeLabel("wan", "wan", "Интернет")
          textFormat: Text.PlainText
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          horizontalAlignment: Text.AlignHCenter
          elide: Text.ElideRight
        }
      }

      // TUN — кнопка вкл/выкл VPN.
      Rectangle {
        id: tunNode
        x: root.tunX
        y: (root.mapH - height) / 2
        width: root.tunW
        height: root.nodeH
        radius: Style.cornerRadius > 0 ? Style.space(8) : 0
        color: tunHover.containsMouse
          ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.2)
          : Qt.rgba(root.accent.r, root.accent.g, root.accent.b, root.vpnOn ? 0.12 : 0.04)
        border.width: root.vpnOn ? 2 : 1
        border.color: root.vpnOn
          ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.8)
          : Qt.rgba(root.muted.r, root.muted.g, root.muted.b, 0.45)
        opacity: root.busyId === "vpn" ? 0.6 : 1

        Behavior on color { ColorAnimation { duration: Style.duration(120) } }

        Column {
          anchors.centerIn: parent
          width: parent.width - Style.space(8)
          spacing: Style.space(1)

          Text {
            width: parent.width
            text: root.nodeLabel("tun", "tun", "TUN")
            textFormat: Text.PlainText
            color: root.vpnOn ? root.foreground : root.muted
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
          }

          Text {
            width: parent.width
            text: root.vpnOn ? "вкл · выключить" : "выкл · включить"
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
          }
        }

        MouseArea {
          id: tunHover
          anchors.fill: parent
          enabled: root.busyId === ""
          hoverEnabled: true
          cursorShape: Qt.PointingHandCursor
          onClicked: root.toggleVpn()
        }
      }

      // Ветки маршрутов.
      Repeater {
        model: root.branchesModel

        delegate: Rectangle {
          id: branchNode
          required property var modelData
          x: root.branchX
          y: modelData.y - height / 2
          width: root.branchW
          height: root.nodeH
          radius: Style.cornerRadius > 0 ? Style.space(8) : 0
          color: modelData.count > 0
            ? Qt.rgba(modelData.color.r, modelData.color.g, modelData.color.b, 0.12)
            : "transparent"
          border.width: 1
          border.color: Qt.rgba(modelData.color.r, modelData.color.g, modelData.color.b,
                                modelData.count > 0 ? 0.7 : 0.25)

          Column {
            anchors.centerIn: parent
            width: parent.width - Style.space(10)
            spacing: Style.space(1)

            Text {
              width: parent.width
              text: branchNode.modelData.label
              textFormat: Text.PlainText
              color: branchNode.modelData.count > 0 ? root.foreground : root.muted
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: branchNode.modelData.count > 0
              horizontalAlignment: Text.AlignHCenter
              elide: Text.ElideRight
            }

            Text {
              width: parent.width
              text: branchNode.modelData.countText
              textFormat: Text.PlainText
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              horizontalAlignment: Text.AlignHCenter
              elide: Text.ElideRight
            }
          }
        }
      }

      // Адресаты — клик листает путь.
      Repeater {
        model: root.targetsModel

        delegate: Rectangle {
          id: targetNode
          required property var modelData
          x: root.targetX
          y: modelData.y - height / 2
          width: root.targetW
          height: root.rowH
          radius: Style.cornerRadius > 0 ? Style.space(8) : 0
          color: targetHover.containsMouse
            ? Qt.rgba(modelData.color.r, modelData.color.g, modelData.color.b, 0.18)
            : Qt.rgba(modelData.color.r, modelData.color.g, modelData.color.b,
                      modelData.active ? 0.08 : 0.03)
          border.width: 1
          border.color: Qt.rgba(modelData.color.r, modelData.color.g, modelData.color.b,
                                modelData.active ? 0.6 : 0.3)
          opacity: root.busyId === modelData.id ? 0.6 : 1

          Behavior on color { ColorAnimation { duration: Style.duration(120) } }

          Column {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.leftMargin: Style.space(8)
            anchors.rightMargin: Style.space(8)
            spacing: 0

            Text {
              width: parent.width
              text: targetNode.modelData.label
              textFormat: Text.PlainText
              color: targetNode.modelData.active ? root.foreground : root.muted
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
              elide: Text.ElideRight
            }

            Text {
              width: parent.width
              text: targetNode.modelData.pathText
                + (targetNode.modelData.active ? "" : " · выкл")
              textFormat: Text.PlainText
              color: targetNode.modelData.active
                ? targetNode.modelData.color : root.muted
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              elide: Text.ElideRight
            }
          }

          MouseArea {
            id: targetHover
            anchors.fill: parent
            enabled: root.busyId === ""
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: root.cycleTarget(targetNode.modelData)
          }
        }
      }
    }

    // Легенда: что означает цвет.
    Row {
      id: legend
      width: parent.width
      spacing: Style.space(12)

      Repeater {
        model: [
          { label: "напрямую", color: root.foreground },
          { label: "обход DPI", color: root.warning },
          { label: "VPN", color: root.accent }
        ]

        delegate: Row {
          id: legendItem
          required property var modelData
          spacing: Style.space(4)

          Rectangle {
            width: Style.space(7)
            height: width
            radius: width / 2
            color: legendItem.modelData.color
            anchors.verticalCenter: parent.verticalCenter
          }

          Text {
            text: legendItem.modelData.label
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            anchors.verticalCenter: parent.verticalCenter
          }
        }
      }
    }

    Text {
      width: parent.width
      text: "Клик по адресату листает его путь · клик по TUN включает или выключает VPN"
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.note !== ""
      text: root.note
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }
  }
}
