// Вкладка «История» (Ф6b): сводка, график уровня и лента переходов.
//
// Данные: history.get {hours} → {ok, rows[], summary, history_summary}.
// Строка истории: {at, level, verdict, vpn, node, items{id: state}};
// сводка: {window, uptime, failures, switches, heals, checks, ok, bad, ...}.
// До первого ответа показывается snapshot.history_summary из state.json —
// там та же сводка, её пишет supervisor.
//
// Чтение с диска, сети нет. preview: previewModel подставляется вместо
// history.get, кнопка «обновить» ничего не зовёт. Агент открытие вкладки
// не тревожит зря: запрос один на подключение.
import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons
import "../components"

Item {
  id: root

  property var snapshot: ({})
  // { rows: [...], summary: {...}, history_summary: {...} } — демо.
  property var previewModel: null
  property int hours: 24

  property var rows: []
  property var summary: ({})
  property var storedSummary: ({})
  property bool busy: false
  property string notice: ""
  property string errorText: ""

  readonly property bool preview: root.previewModel !== null
    && root.previewModel !== undefined && typeof root.previewModel === "object"
  readonly property var snap: (root.snapshot && typeof root.snapshot === "object")
    ? root.snapshot : ({})
  readonly property var snapSummary: (root.snap.history_summary
    && typeof root.snap.history_summary === "object") ? root.snap.history_summary : ({})

  readonly property string fontFamily: Style.font.family
  readonly property color fg: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: Commons.Color.urgent
  readonly property color warning: Commons.Color.warning
  readonly property color muted: Commons.Color.muted
  readonly property color dim: Qt.darker(root.fg, 1.55)
  readonly property color hairline: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
  readonly property color hoverFill: Style.hoverFillFor(root.fg, root.accent)

  readonly property int feedLimit: 12

  implicitHeight: column.implicitHeight

  Component.onCompleted: root.load()

  onRowsChanged: graph.requestPaint()

  Connections {
    target: Backend

    function onConnectedChanged() {
      if (Backend.connected && !root.preview && root.rows.length === 0) root.request()
    }
  }

  // --- данные -----------------------------------------------------------
  function load() {
    root.errorText = ""
    if (root.preview) {
      root.applyPreview()
      return
    }
    if (Backend.connected) root.request()
  }

  function applyPreview() {
    var source = root.previewModel
    root.rows = Array.isArray(source.rows) ? source.rows : []
    root.summary = (source.summary && typeof source.summary === "object")
      ? source.summary : ({})
    root.storedSummary = (source.history_summary && typeof source.history_summary === "object")
      ? source.history_summary : ({})
    console.log("HistoryPage preview: rows=" + root.rows.length
      + " uptime=" + root.numberText("uptime") + " failures=" + root.numberText("failures")
      + " switches=" + root.numberText("switches") + " heals=" + root.numberText("heals"))
  }

  function request() {
    if (root.busy) return
    root.busy = true
    root.errorText = ""
    root.notice = ""
    if (root.preview) {
      root.busy = false
      root.notice = "демо: история уже загружена"
      return
    }
    Backend.invoke("history.get", { hours: root.hours }, function(result, error) {
      root.busy = false
      if (error) {
        root.errorText = error
        return
      }
      if (result && result.ok === false) {
        root.errorText = String(result.error || "история не получена")
        return
      }
      if (!result || typeof result !== "object") return
      root.rows = Array.isArray(result.rows) ? result.rows : []
      root.summary = (result.summary && typeof result.summary === "object")
        ? result.summary : ({})
      root.storedSummary = (result.history_summary && typeof result.history_summary === "object")
        ? result.history_summary : ({})
      root.notice = "обновлено: " + root.rows.length + " записей"
    })
  }

  // Значение сводки: свежая (summary) → сохранённая (state) → «—».
  function metric(key) {
    if (root.summary && root.summary[key] !== undefined && root.summary[key] !== null)
      return root.summary[key]
    if (root.storedSummary && root.storedSummary[key] !== undefined
        && root.storedSummary[key] !== null) return root.storedSummary[key]
    if (root.snapSummary && root.snapSummary[key] !== undefined
        && root.snapSummary[key] !== null) return root.snapSummary[key]
    return null
  }

  function numberText(key) {
    var value = root.metric(key)
    if (value === null || value === undefined || value === "") return "—"
    return String(value)
  }

  function uptimeText() {
    var value = root.metric("uptime")
    if (value === null || value === undefined || value === "") return "—"
    return String(value) + "%"
  }

  readonly property string summaryLine: {
    var window = root.metric("window_hours")
    var parts = [
      "аптайм " + root.uptimeText(),
      "сбоев " + root.numberText("failures"),
      "смен сервера " + root.numberText("switches"),
      "лечений " + root.numberText("heals"),
      "записей " + root.numberText("checks")
    ]
    if (window !== null) parts.push("окно " + String(window) + " ч")
    return parts.join(" · ")
  }

  // --- уровни -----------------------------------------------------------
  function levelColor(level) {
    if (level === "ok") return root.accent
    if (level === "degraded") return root.warning
    if (level === "down") return root.urgent
    return root.muted
  }

  function levelLabel(level) {
    if (level === "ok") return "в порядке"
    if (level === "degraded") return "с замечаниями"
    if (level === "down") return "сбой"
    if (level === "unknown" || level === "") return "нет данных"
    return String(level)
  }

  function levelRank(level) {
    if (level === "ok") return 0
    if (level === "degraded") return 1
    if (level === "down") return 2
    return -1
  }

  function failedItems(row) {
    var items = (row && typeof row.items === "object") ? row.items : null
    if (!items) return ""
    var out = []
    for (var id in items) {
      var state = String(items[id] || "")
      if (state === "" || state === "ok") continue
      out.push(id + ": " + state)
    }
    return out.join(" · ")
  }

  function rowNode(row) {
    var node = String((row && row.node) || "").trim()
    if (node === "") return ""
    var parts = node.split(":")
    if (parts.length === 2) {
      var name = parts[1] !== "" ? parts[1] : "auto"
      return (parts[0] !== "-1" ? "#" + parts[0] + " " : "") + name
    }
    return node
  }

  function pad2(value) {
    var text = String(value)
    return text.length < 2 ? "0" + text : text
  }

  function timeText(ts) {
    var moment = Number(ts || 0)
    if (moment <= 0) return "—"
    var when = new Date(moment * 1000)
    var now = new Date()
    var sameDay = when.getFullYear() === now.getFullYear()
      && when.getMonth() === now.getMonth() && when.getDate() === now.getDate()
    var clock = root.pad2(when.getHours()) + ":" + root.pad2(when.getMinutes())
    if (sameDay) return clock
    return root.pad2(when.getDate()) + "." + root.pad2(when.getMonth() + 1) + " " + clock
  }

  readonly property var feed: {
    var list = Array.isArray(root.rows) ? root.rows.slice() : []
    list.reverse()
    return list.slice(0, root.feedLimit)
  }

  // --- кнопка -----------------------------------------------------------
  component ActionButton: Rectangle {
    id: action
    property string label: ""
    signal activated()

    implicitWidth: Math.max(Style.space(76), actionLabel.implicitWidth + Style.space(18))
    implicitHeight: Style.space(26)
    width: implicitWidth
    height: implicitHeight
    radius: Style.cornerRadius > 0 ? Style.space(7) : 0
    color: actionHover.containsMouse && action.enabled ? root.hoverFill : "transparent"
    border.width: 1
    border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.16)
    opacity: action.enabled ? 1 : 0.5

    Behavior on color { ColorAnimation { duration: Style.duration(120) } }

    Text {
      id: actionLabel
      anchors.centerIn: parent
      text: action.label
      textFormat: Text.PlainText
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }

    MouseArea {
      id: actionHover
      anchors.fill: parent
      enabled: action.enabled
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: action.activated()
    }
  }

  // --- разметка ---------------------------------------------------------
  Column {
    id: column
    width: parent.width
    spacing: Style.space(10)

    // --- сводка ---------------------------------------------------------
    Card {
      width: parent.width
      title: "Сводка"
      icon: "◷"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: root.summaryLine
        textFormat: Text.PlainText
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }

      Row {
        width: parent.width
        spacing: Style.space(10)

        ActionButton {
          label: root.busy ? "читаю…" : "Обновить"
          enabled: !root.busy
          onActivated: root.request()
        }

        Text {
          width: Math.max(0, parent.width - parent.spacing - Style.space(80))
          anchors.verticalCenter: parent.verticalCenter
          text: "history.get · " + String(root.hours) + " ч"
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          horizontalAlignment: Text.AlignRight
          elide: Text.ElideLeft
        }
      }
    }

    // --- график уровня --------------------------------------------------
    Card {
      width: parent.width
      title: "Уровень"
      icon: "⌁"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Row {
        width: parent.width
        spacing: Style.space(10)

        Repeater {
          model: [{ level: "ok", label: "в порядке" },
                  { level: "degraded", label: "замечания" },
                  { level: "down", label: "сбой" }]

          delegate: Text {
            required property var modelData
            text: "■ " + String(modelData.label)
            textFormat: Text.PlainText
            color: root.levelColor(String(modelData.level))
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }

      Canvas {
        id: graph
        width: parent.width
        height: Style.space(56)
        onWidthChanged: requestPaint()

        onPaint: {
          var ctx = getContext("2d")
          ctx.reset()
          var w = width
          var h = height
          if (w <= 0 || h <= 0) return

          var pad = Style.space(3)
          var plotH = Math.max(1, h - pad * 2)

          ctx.strokeStyle = "rgba(" + Math.round(root.fg.r * 255) + ","
            + Math.round(root.fg.g * 255) + "," + Math.round(root.fg.b * 255) + ",0.12)"
          ctx.lineWidth = 1
          for (var g = 0; g <= 2; g++) {
            var gy = pad + plotH * g / 2
            ctx.beginPath()
            ctx.moveTo(0, gy)
            ctx.lineTo(w, gy)
            ctx.stroke()
          }

          var points = root.rows
          var n = points.length
          if (n === 0) return

          function xAt(index) {
            return n <= 1 ? w / 2 : (index / (n - 1)) * w
          }
          // ok — низ, down — верх: рост уровня виден как подъём линии.
          function yAt(rank) {
            return pad + plotH - (rank / 2) * plotH
          }
          function colorOf(level, alpha) {
            var value = root.levelColor(level)
            return "rgba(" + Math.round(value.r * 255) + ","
              + Math.round(value.g * 255) + "," + Math.round(value.b * 255) + "," + alpha + ")"
          }

          var previousRank = -1
          var previousLevel = ""
          for (var i = 0; i < n; i++) {
            var row = points[i] || ({})
            var rank = root.levelRank(String(row.level || ""))
            var level = String(row.level || "")
            if (rank < 0) {
              previousRank = -1
              previousLevel = ""
              continue
            }
            if (previousRank >= 0) {
              var worse = rank > previousRank ? level : previousLevel
              ctx.beginPath()
              ctx.moveTo(xAt(i - 1), yAt(previousRank))
              ctx.lineTo(xAt(i), yAt(previousRank))
              ctx.lineTo(xAt(i), yAt(rank))
              ctx.strokeStyle = colorOf(worse, 0.9)
              ctx.lineWidth = 1.6
              ctx.lineJoin = "round"
              ctx.stroke()
            }
            ctx.beginPath()
            ctx.arc(xAt(i), yAt(rank), 1.8, 0, Math.PI * 2)
            ctx.fillStyle = colorOf(level, 1)
            ctx.fill()
            previousRank = rank
            previousLevel = level
          }

          if (n === 1) {
            var single = String((points[0] || {}).level || "")
            if (single !== "") {
              ctx.beginPath()
              ctx.arc(w / 2, yAt(root.levelRank(single)), 2.4, 0, Math.PI * 2)
              ctx.fillStyle = colorOf(single, 1)
              ctx.fill()
            }
          }
        }
      }

      Text {
        width: parent.width
        visible: root.rows.length === 0
        text: "истории пока нет: запись появится после первого отчёта агента"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }
    }

    // --- лента переходов ------------------------------------------------
    Card {
      width: parent.width
      title: "Переходы"
      icon: "≡"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: "новые сверху, не больше " + root.feedLimit + " записей"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Repeater {
        model: root.feed

        delegate: Item {
          id: rowItem
          required property var modelData
          width: parent.width
          height: Math.max(rowText.implicitHeight, rowMeta.implicitHeight, Style.space(18))

          readonly property string level: String(rowItem.modelData.level || "unknown")
          readonly property string problems: root.failedItems(rowItem.modelData)

          Rectangle {
            id: dot
            width: Style.space(7)
            height: width
            radius: width / 2
            color: root.levelColor(rowItem.level)
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
          }

          Text {
            id: rowText
            anchors.left: dot.right
            anchors.leftMargin: Style.space(8)
            anchors.right: rowMeta.left
            anchors.rightMargin: Style.space(8)
            anchors.verticalCenter: parent.verticalCenter
            text: root.timeText(rowItem.modelData.at) + " · "
              + root.levelLabel(rowItem.level)
              + (String(rowItem.modelData.vpn || "") !== ""
                 ? " · vpn " + String(rowItem.modelData.vpn) : "")
              + (root.rowNode(rowItem.modelData) !== ""
                 ? " · " + root.rowNode(rowItem.modelData) : "")
              + (rowItem.problems !== "" ? " · " + rowItem.problems : "")
            textFormat: Text.PlainText
            color: root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            elide: Text.ElideRight
          }

          Text {
            id: rowMeta
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: String(rowItem.modelData.verdict || "")
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }

      Text {
        width: parent.width
        visible: root.feed.length === 0
        text: "переходов нет"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }
    }

    Text {
      width: parent.width
      visible: root.errorText !== ""
      text: root.errorText
      textFormat: Text.PlainText
      color: root.urgent
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.notice !== ""
      text: root.notice
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }
  }
}
