// «Путь трафика» — основной экран управления на Главной (план 10.2, G1).
//
// Схема отражает реальную логику: обычный трафик идёт НАПРЯМУЮ, а обход DPI
// и VPN — исключения только для проблемных ресурсов:
//
//   [Ноутбук] ══► [Напрямую] ══► [Интернет]      основной путь
//        │
//        └─(если не работает)─► [Обход DPI] ──► YouTube, Discord
//                             └► [VPN]       ──► Заблокированные, Telegram
//
// TUN — не хоп: он перехватывает трафик, но пропускает его напрямую, поэтому
// показан тонкой пометкой под устройством. Адресат — чип в ветке своего
// пути; клик по чипу листает путь, клик по VPN включает/выключает туннель.
// «Заблокированные» — путь VPN (Re:filter), рядом число доменов, если оно
// есть в снапшоте.
//
// В preview клики только меняют локальную подсветку и пишут строку — ни
// агент, ни сеть не трогаются. Остальные действия — Backend.invoke:
// `youtube.via_vpn`, `discord.via`, `telegram.mode`, `refilter.on/off`,
// `route.set`/`route.unset`.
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

  // Локальные подмены поверх снапшота: id адресата → путь; VPN вкл/выкл.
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

  // Основной путь — всегда напрямую; это и есть умолчание схемы.
  readonly property bool directDefault: true

  // --- геометрия --------------------------------------------------------
  readonly property real pad: Style.space(12)
  readonly property real boxH: Math.max(Style.space(40),
    Style.font.bodySmall + Style.font.caption + Style.space(16))
  readonly property real deviceW: Math.max(Style.space(104), Style.font.bodySmall * 9)
  readonly property real arrowW: Style.space(30)
  readonly property real laneMinW: Style.space(96)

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

  function overridePath(id) {
    var value = root.overrides ? root.overrides[String(id)] : undefined
    return value === undefined ? "" : String(value)
  }

  // Число доменов у адресата: агент может прислать count/domains, иначе 0.
  function domainCount(item) {
    var count = Number(item.count)
    if (isFinite(count) && count > 0) return Math.floor(count)
    var list = item.domains
    if (list && list.length !== undefined) return list.length
    return 0
  }

  function pluralDomains(count) {
    var tail = count % 100
    if (tail >= 11 && tail <= 14) return "доменов"
    tail = count % 10
    if (tail === 1) return "домен"
    if (tail >= 2 && tail <= 4) return "домена"
    return "доменов"
  }

  function chipLabel(item) {
    var text = String(item.label || item.domain || "адресат")
    if (String(item.id || "") === "blocked") {
      var count = root.domainCount(item)
      if (count > 0) text += " · " + count + " " + root.pluralDomains(count)
    }
    return text
  }

  function tunNote() {
    var node = root.nodeFor("tun", "tun")
    var name = node ? String(node.label || "") : ""
    var head = "TUN"
    if (name !== "" && name !== head) head += " " + name
    return head + " перехватывает, но пропускает напрямую"
  }

  readonly property var targetsModel: root.buildTargets()
  readonly property var directList: root.filterPath("direct")
  readonly property var dpiList: root.filterPath("dpi")
  readonly property var vpnList: root.filterPath("vpn")

  readonly property int blockedCount: {
    for (var i = 0; i < root.targetsModel.length; i++) {
      if (String(root.targetsModel[i].id || "") === "blocked")
        return root.domainCount(root.targetsModel[i])
    }
    return 0
  }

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
        count: root.domainCount(item),
        raw: item
      })
    }
    return out
  }

  function filterPath(path) {
    var out = []
    for (var i = 0; i < root.targetsModel.length; i++) {
      if (root.targetsModel[i].path === path) out.push(root.targetsModel[i])
    }
    return out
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

  Component.onCompleted: {
    if (root.preview) {
      console.log("NetworkMap preview: directDefault=" + root.directDefault
        + ", blockedCount=" + root.blockedCount)
    }
  }

  // --- элементы схемы ---------------------------------------------------
  // Стрелка: линия с наконечником в зазоре. Canvas, чтобы толщина читалась.
  component Arrow: Item {
    id: arrow
    property color tint: Commons.Color.foreground
    property bool live: true

    implicitWidth: Style.space(30)
    implicitHeight: root.boxH

    onTintChanged: paint.requestPaint()
    onLiveChanged: paint.requestPaint()
    onWidthChanged: paint.requestPaint()
    onHeightChanged: paint.requestPaint()

    Canvas {
      id: paint
      anchors.fill: parent

      onPaint: {
        var ctx = getContext("2d")
        ctx.reset()
        if (width <= 0 || height <= 0) return
        var cy = height / 2
        var endX = width - 4
        var alpha = arrow.live ? 0.8 : 0.25
        var style = "rgba(" + Math.round(arrow.tint.r * 255) + ","
          + Math.round(arrow.tint.g * 255) + "," + Math.round(arrow.tint.b * 255)
          + "," + alpha + ")"
        ctx.strokeStyle = style
        ctx.fillStyle = style
        ctx.lineWidth = arrow.live ? 2 : 1
        ctx.lineCap = "round"

        ctx.beginPath()
        ctx.moveTo(1, cy)
        ctx.lineTo(endX - 1, cy)
        ctx.stroke()

        ctx.beginPath()
        ctx.moveTo(endX + 3, cy)
        ctx.lineTo(endX - 4, cy - 4)
        ctx.lineTo(endX - 4, cy + 4)
        ctx.closePath()
        ctx.fill()
      }
    }
  }

  // Чип адресата: цвет и активность — по его пути, клик листает путь.
  component Chip: Rectangle {
    id: chip
    property var map: null
    property var target: ({})
    property bool hovered: false

    readonly property string chipPath: chip.map ? String(chip.map.normalizePath(chip.target.path)) : "direct"
    readonly property color tint: chip.map ? chip.map.pathColor(chip.chipPath) : Commons.Color.foreground
    readonly property bool live: chip.map ? chip.map.pathActive(chip.chipPath) : true

    implicitWidth: chipText.implicitWidth + Style.space(18)
    implicitHeight: Math.max(Style.space(24), Style.font.bodySmall + Style.space(9))
    radius: height / 2
    color: chip.hovered
      ? Qt.rgba(chip.tint.r, chip.tint.g, chip.tint.b, 0.24)
      : (chip.live ? Qt.rgba(chip.tint.r, chip.tint.g, chip.tint.b, 0.12) : "transparent")
    border.width: 1
    border.color: Qt.rgba(chip.tint.r, chip.tint.g, chip.tint.b, chip.live ? 0.6 : 0.28)
    opacity: chip.live ? 1 : 0.55

    Behavior on color { ColorAnimation { duration: Style.duration(120) } }

    Text {
      id: chipText
      anchors.centerIn: parent
      text: chip.map ? chip.map.chipLabel(chip.target) : ""
      textFormat: Text.PlainText
      color: chip.tint
      font.family: Style.font.family
      font.pixelSize: Style.font.bodySmall
      font.bold: chip.live
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: chip.hovered = true
      onExited: chip.hovered = false
      onClicked: if (chip.map) chip.map.cycleTarget(chip.target)
    }
  }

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

    Text {
      id: caption
      width: parent.width
      text: "Обычный трафик — напрямую. Обход и VPN — только для проблемных."
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    // Основной путь: устройство → напрямую → интернет.
    Row {
      id: mainRow
      width: parent.width
      height: root.boxH
      spacing: 0

      Rectangle {
        id: deviceBox
        width: root.deviceW
        height: root.boxH
        radius: Style.cornerRadius > 0 ? Style.space(9) : 0
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.07)
        border.width: 1
        border.color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.35)

        Text {
          anchors.centerIn: parent
          width: parent.width - Style.space(10)
          text: "Ноутбук"
          textFormat: Text.PlainText
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          font.bold: true
          horizontalAlignment: Text.AlignHCenter
          elide: Text.ElideRight
        }
      }

      Arrow {
        tint: root.foreground
        live: true
      }

      Rectangle {
        id: directBox
        width: Math.max(Style.space(104), directLabel.implicitWidth + Style.space(20))
        height: root.boxH
        radius: Style.cornerRadius > 0 ? Style.space(9) : 0
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.1)
        border.width: 1
        border.color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.55)

        Column {
          anchors.centerIn: parent
          spacing: Style.space(1)

          Text {
            id: directLabel
            text: "Напрямую"
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
          }

          Text {
            text: "по умолчанию"
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }

      Arrow {
        tint: root.foreground
        live: true
      }

      Rectangle {
        id: wanBox
        width: Math.max(Style.space(104), wanLabel.implicitWidth + Style.space(20))
        height: root.boxH
        radius: Style.cornerRadius > 0 ? Style.space(9) : 0
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.07)
        border.width: 1
        border.color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.35)

        Column {
          anchors.centerIn: parent
          spacing: Style.space(1)

          Text {
            id: wanLabel
            text: root.nodeLabel("wan", "wan", "Интернет")
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
          }

          Text {
            text: "весь обычный трафик"
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }
    }

    // TUN — не хоп, а пометка: перехватывает, но пропускает напрямую.
    Text {
      width: parent.width
      text: root.tunNote()
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    // Ветка-исключение: от устройства вниз, только для проблемных ресурсов.
    Item {
      id: stem
      width: parent.width
      height: Style.space(22)

      Canvas {
        id: stemPaint
        anchors.fill: parent

        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        Component.onCompleted: requestPaint()

        onPaint: {
          var ctx = getContext("2d")
          ctx.reset()
          if (width <= 0 || height <= 0) return
          var cx = Math.min(root.deviceW / 2, width / 2)
          var style = "rgba(" + Math.round(root.muted.r * 255) + ","
            + Math.round(root.muted.g * 255) + "," + Math.round(root.muted.b * 255)
            + ",0.5)"
          ctx.strokeStyle = style
          ctx.fillStyle = style
          ctx.lineWidth = 1
          ctx.beginPath()
          ctx.moveTo(cx, 0)
          ctx.lineTo(cx, height - 3)
          ctx.stroke()
          ctx.beginPath()
          ctx.moveTo(cx, height)
          ctx.lineTo(cx - 3, height - 6)
          ctx.lineTo(cx + 3, height - 6)
          ctx.closePath()
          ctx.fill()
        }
      }

      Text {
        x: Math.min(root.deviceW / 2, stem.width / 2) + Style.space(12)
        anchors.verticalCenter: parent.verticalCenter
        text: "(если не работает в РФ)"
        textFormat: Text.PlainText
        color: root.muted
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }
    }

    // Ветка «Обход DPI».
    Row {
      id: dpiRow
      width: parent.width
      spacing: Style.space(6)

      Rectangle {
        id: dpiBox
        width: Math.max(root.laneMinW, dpiTitle.implicitWidth + Style.space(20))
        height: root.boxH
        radius: Style.cornerRadius > 0 ? Style.space(9) : 0
        color: Qt.rgba(root.warning.r, root.warning.g, root.warning.b,
                       root.zapretOn && root.dpiList.length > 0 ? 0.14 : 0.05)
        border.width: 1
        border.color: Qt.rgba(root.warning.r, root.warning.g, root.warning.b,
                              root.zapretOn && root.dpiList.length > 0 ? 0.75 : 0.3)
        opacity: root.zapretOn ? 1 : 0.6

        Column {
          anchors.centerIn: parent
          spacing: Style.space(1)

          Text {
            id: dpiTitle
            text: root.nodeLabel("zapret", "dpi", "Обход DPI")
            textFormat: Text.PlainText
            color: root.zapretOn ? root.warning : root.muted
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
          }

          Text {
            text: root.zapretOn ? "включён" : "выключен"
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }

      Arrow {
        width: Style.space(22)
        height: root.boxH
        tint: root.warning
        live: root.zapretOn && root.dpiList.length > 0
      }

      Item {
        height: Math.max(root.boxH, dpiChips.implicitHeight)
        width: Math.max(0, dpiRow.width - dpiBox.width - Style.space(22)
                        - dpiRow.spacing * 2)

        Flow {
          id: dpiChips
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(6)

          Repeater {
            model: root.dpiList

            delegate: Chip {
              required property var modelData
              map: root
              target: modelData
            }
          }
        }

        Text {
          visible: root.dpiList.length === 0
          anchors.verticalCenter: parent.verticalCenter
          text: "не используется"
          textFormat: Text.PlainText
          color: root.muted
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }

    // Ветка «VPN»: клик по боксу включает/выключает туннель.
    Row {
      id: vpnRow
      width: parent.width
      spacing: Style.space(6)

      Rectangle {
        id: vpnBox
        width: Math.max(root.laneMinW, vpnTitle.implicitWidth + Style.space(20))
        height: root.boxH
        radius: Style.cornerRadius > 0 ? Style.space(9) : 0
        color: vpnHover.containsMouse
          ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.24)
          : Qt.rgba(root.accent.r, root.accent.g, root.accent.b, root.vpnOn ? 0.14 : 0.05)
        border.width: root.vpnOn ? 2 : 1
        border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b,
                              root.vpnOn ? 0.8 : 0.3)
        opacity: root.busyId === "vpn" ? 0.6 : 1

        Behavior on color { ColorAnimation { duration: Style.duration(120) } }

        Column {
          anchors.centerIn: parent
          spacing: Style.space(1)

          Text {
            id: vpnTitle
            text: root.nodeLabel("vpn", "vpn", "VPN")
            textFormat: Text.PlainText
            color: root.vpnOn ? root.foreground : root.muted
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
          }

          Text {
            text: root.vpnOn ? "вкл · выключить" : "выкл · включить"
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }

        MouseArea {
          id: vpnHover
          anchors.fill: parent
          enabled: root.busyId === ""
          hoverEnabled: true
          cursorShape: Qt.PointingHandCursor
          onClicked: root.toggleVpn()
        }
      }

      Arrow {
        width: Style.space(22)
        height: root.boxH
        tint: root.accent
        live: root.vpnOn && root.vpnList.length > 0
      }

      Item {
        height: Math.max(root.boxH, vpnChips.implicitHeight)
        width: Math.max(0, vpnRow.width - vpnBox.width - Style.space(22)
                        - vpnRow.spacing * 2)

        Flow {
          id: vpnChips
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(6)

          Repeater {
            model: root.vpnList

            delegate: Chip {
              required property var modelData
              map: root
              target: modelData
            }
          }
        }

        Text {
          visible: root.vpnList.length === 0
          anchors.verticalCenter: parent.verticalCenter
          text: "не используется"
          textFormat: Text.PlainText
          color: root.muted
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }

    // Что конкретно идёт напрямую: локальные сервисы и свои маршруты.
    Column {
      id: directRow
      width: parent.width
      spacing: Style.space(3)
      visible: root.directList.length > 0

      Text {
        text: "напрямую:"
        textFormat: Text.PlainText
        color: root.muted
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Flow {
        width: parent.width
        spacing: Style.space(6)

        Repeater {
          model: root.directList

          delegate: Chip {
            required property var modelData
            map: root
            target: modelData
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
      text: "Клик по адресату листает его путь · клик по VPN включает или выключает"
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
