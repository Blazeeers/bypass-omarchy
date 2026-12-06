// Сетевая карта пути (план 10.2, G1).
//
// Слева WAN, затем TUN, справа развилка direct / dpi (zapret) / vpn и
// колонка адресатов. Каждый адресат соединён дугой со своей веткой и
// подсвечен её цветом. Линии рисует Canvas, узлы — обычные Rectangle/Text,
// поэтому текст остаётся чётким и переносимым темой.
//
// «Бегущие» точки — единственная анимация: фаза 0…1 гоняет точки по
// активным рёбрам. При Style.reduceMotion она выключена, тяжёлых списков
// здесь нет. Никаких запросов и таймеров: только перерисовка netmap.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  // Снимок: {nodes, edges, targets, paths, vpn_on, zapret_active}.
  property var netmap: ({})

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color warning: Commons.Color.warning
  property color urgent: Commons.Color.urgent
  property color muted: Commons.Color.muted

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)

  readonly property var nodes: (root.netmap && root.netmap.nodes) ? root.netmap.nodes : []
  readonly property var targets: (root.netmap && root.netmap.targets) ? root.netmap.targets : []
  readonly property bool vpnOn: root.netmap ? root.netmap.vpn_on === true : false
  readonly property bool zapretOn: root.netmap ? root.netmap.zapret_active === true : false

  // --- геометрия --------------------------------------------------------
  readonly property real colGap: Style.space(10)
  readonly property real nodeW: Style.space(54)
  readonly property real tunW: Style.space(54)
  readonly property real branchW: Style.space(70)
  readonly property real rowH: Math.max(Style.space(18), Style.font.bodySmall + Style.space(6))
  readonly property int targetCount: root.targets.length
  readonly property real targetAreaH: Math.max(root.rowH * Math.max(1, root.targetCount),
                                              Style.space(64))
  readonly property real mapH: Math.max(Style.space(120), root.targetAreaH + Style.space(4))

  readonly property real tunX: root.nodeW + root.colGap
  readonly property real branchX: root.tunX + root.tunW + root.colGap
  readonly property real targetW: Math.max(Style.space(72),
                                           width - (root.branchX + root.branchW + root.colGap))
  readonly property real targetX: Math.max(root.branchX + root.branchW + root.colGap,
                                           width - root.targetW)

  implicitHeight: root.mapH
  implicitWidth: Style.space(320)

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

  readonly property var targetsModel: root.buildTargets()
  readonly property var branchesModel: root.buildBranches()

  function buildTargets() {
    var list = root.targets
    var out = []
    var total = list.length * root.rowH
    var top = Math.max(0, (root.mapH - total) / 2)
    for (var i = 0; i < list.length; i++) {
      var item = list[i] || {}
      var path = root.normalizePath(item.path)
      out.push({
        id: String(item.id || ("target-" + i)),
        label: String(item.label || item.domain || "маршрут"),
        path: path,
        active: root.pathActive(path),
        color: root.pathColor(path),
        y: top + i * root.rowH + root.rowH / 2
      })
    }
    return out
  }

  function buildBranches() {
    var order = ["direct", "dpi", "vpn"]
    var fallback = ["Напрямую", "Обход DPI", "VPN"]
    var kinds = ["direct", "zapret", "vpn"]
    var details = ["РФ и приватные", "zapret", "auto"]
    var out = []
    for (var oi = 0; oi < order.length; oi++) {
      var path = order[oi]
      var sum = 0
      var count = 0
      for (var i = 0; i < root.targetsModel.length; i++) {
        if (root.targetsModel[i].path === path) {
          sum += root.targetsModel[i].y
          count += 1
        }
      }
      // Ветка без адресатов всё равно видна — иначе карта «теряет» маршрут.
      var y = count > 0 ? sum / count : root.mapH * (oi + 1) / 4
      out.push({
        path: path,
        y: y,
        label: root.nodeLabel(kinds[oi], path, fallback[oi]),
        detail: root.nodeDetail(kinds[oi], path, details[oi]),
        active: root.pathActive(path),
        color: root.pathColor(path)
      })
    }
    return out
  }

  function edgeList() {
    var edges = []
    var cy = root.mapH / 2
    // WAN → TUN.
    edges.push({ x1: root.nodeW, y1: cy, x2: root.tunX, y2: cy,
                 active: true, color: root.foreground, width: 1.4 })
    // TUN → ветка.
    for (var i = 0; i < root.branchesModel.length; i++) {
      var branch = root.branchesModel[i]
      edges.push({ x1: root.tunX + root.tunW, y1: cy, x2: root.branchX, y2: branch.y,
                   active: branch.active, color: branch.color,
                   width: branch.active ? 1.6 : 1.1 })
    }
    // Ветка → адресат.
    for (var t = 0; t < root.targetsModel.length; t++) {
      var target = root.targetsModel[t]
      var source = root.branchesModel[0]
      for (var b = 0; b < root.branchesModel.length; b++) {
        if (root.branchesModel[b].path === target.path) source = root.branchesModel[b]
      }
      edges.push({ x1: root.branchX + root.branchW, y1: source.y,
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

  // Точка на кубической кривой: P0→(midX,y1)→(midX,y2)→P3.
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
  onNetmapChanged: mapCanvas.requestPaint()
  onTargetsModelChanged: mapCanvas.requestPaint()
  onBranchesModelChanged: mapCanvas.requestPaint()
  onVisibleChanged: if (root.visible) mapCanvas.requestPaint()

  // --- линии и точки ----------------------------------------------------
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
        ctx.strokeStyle = root.cssColor(edge.color, edge.active ? 0.8 : 0.22)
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

  // --- WAN и TUN --------------------------------------------------------
  Rectangle {
    id: wanNode
    x: 0
    y: (root.mapH - height) / 2
    width: root.nodeW
    height: Style.space(40)
    radius: Style.cornerRadius > 0 ? Style.space(8) : 0
    color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.05)
    border.width: 1
    border.color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.25)

    Column {
      anchors.centerIn: parent
      width: parent.width - Style.space(6)
      spacing: Style.space(1)
      Text {
        width: parent.width
        text: root.nodeLabel("wan", "wan", "Интернет")
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        horizontalAlignment: Text.AlignHCenter
        elide: Text.ElideRight
      }
      Text {
        width: parent.width
        text: root.nodeDetail("wan", "wan", "")
        visible: text !== ""
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        horizontalAlignment: Text.AlignHCenter
        elide: Text.ElideRight
      }
    }
  }

  Rectangle {
    id: tunNode
    x: root.tunX
    y: (root.mapH - height) / 2
    width: root.tunW
    height: Style.space(44)
    radius: Style.cornerRadius > 0 ? Style.space(8) : 0
    color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, root.vpnOn ? 0.1 : 0.04)
    border.width: 1
    border.color: root.vpnOn
      ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.7)
      : Qt.rgba(root.muted.r, root.muted.g, root.muted.b, 0.4)

    Column {
      anchors.centerIn: parent
      width: parent.width - Style.space(6)
      spacing: Style.space(1)
      Text {
        width: parent.width
        text: root.nodeLabel("tun", "tun", "TUN")
        color: root.vpnOn ? root.foreground : root.muted
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
        horizontalAlignment: Text.AlignHCenter
        elide: Text.ElideRight
      }
      Text {
        width: parent.width
        text: root.vpnOn ? "TUN" : "выкл"
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        horizontalAlignment: Text.AlignHCenter
      }
    }
  }

  // --- ветки ------------------------------------------------------------
  Repeater {
    model: root.branchesModel

    delegate: Rectangle {
      required property var modelData
      x: root.branchX
      y: modelData.y - height / 2
      width: root.branchW
      height: Style.space(28)
      radius: Style.cornerRadius > 0 ? Style.space(7) : 0
      color: modelData.active
        ? Qt.rgba(modelData.color.r, modelData.color.g, modelData.color.b, 0.12)
        : "transparent"
      border.width: 1
      border.color: Qt.rgba(modelData.color.r, modelData.color.g, modelData.color.b,
                            modelData.active ? 0.75 : 0.28)

      Text {
        anchors.centerIn: parent
        width: parent.width - Style.space(6)
        text: modelData.label
        color: modelData.active ? root.foreground : root.muted
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: modelData.active
        horizontalAlignment: Text.AlignHCenter
        elide: Text.ElideRight
      }
    }
  }

  // --- адресаты ---------------------------------------------------------
  Repeater {
    model: root.targetsModel

    delegate: Item {
      required property var modelData
      x: root.targetX
      y: modelData.y - height / 2
      width: root.targetW
      height: root.rowH

      Rectangle {
        id: targetDot
        width: Style.space(7)
        height: width
        radius: width / 2
        color: modelData.color
        opacity: modelData.active ? 1 : 0.45
        anchors.verticalCenter: parent.verticalCenter
      }

      Text {
        anchors.left: targetDot.right
        anchors.leftMargin: Style.space(6)
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        text: modelData.label
        textFormat: Text.PlainText
        color: modelData.active ? root.foreground : root.muted
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        elide: Text.ElideRight
      }
    }
  }
}
