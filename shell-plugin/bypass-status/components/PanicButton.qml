// Аварийное выключение «Отключить всё» (Ф7b, п.31).
//
// Кнопка danger-стиля с inline-подтверждением: один клик только спрашивает,
// второй — вызывает `panic.disable_all`. Ответ агента показывается списком
// шагов: done / skipped / failed и причина. Шаг zapret честно приходит
// skipped («нужны права»), если polkit не дал остановить службу — панель не
// выдаёт это за успех.
//
// `previewModel` — демо-режим: готовый отчёт подставляется, Backend не
// вызывается вообще. Таймеров и авто-повторов здесь нет.
pragma ComponentBehavior: Bound

import QtQuick
import qs.Commons
import qs.Commons as Commons

Card {
  id: root

  title: "Аварийно"
  icon: "⏻"

  // Демо: готовый ответ panic.disable_all.
  property var previewModel: null
  property color warning: Commons.Color.warning
  property color muted: Commons.Color.muted

  property bool confirming: false
  property bool busy: false
  property var report: null
  property string errorText: ""

  readonly property bool preview: root.previewModel !== null
    && root.previewModel !== undefined && typeof root.previewModel === "object"
  // В демо без нажатия показываем образец отчёта: так проверяется вёрстка
  // шагов, но заголовок «готово» не врёт — он появляется только после run().
  readonly property var shownReport: root.report !== null ? root.report
    : (root.preview ? root.previewModel : null)
  readonly property var steps: (root.shownReport && root.shownReport.steps
    && root.shownReport.steps.length) ? root.shownReport.steps : []

  // --- действия ---------------------------------------------------------
  function ask() {
    if (root.busy) return
    root.confirming = true
    root.errorText = ""
  }

  function cancel() {
    if (root.busy) return
    root.confirming = false
  }

  function run() {
    if (root.busy) return
    if (root.preview) {
      root.confirming = false
      root.report = root.previewModel
      return
    }
    root.busy = true
    root.errorText = ""
    Backend.invoke("panic.disable_all", {}, function(result, error) {
      root.busy = false
      root.confirming = false
      if (error) {
        root.errorText = error
        return
      }
      if (!result || typeof result !== "object") {
        root.errorText = "агент не вернул отчёт"
        return
      }
      root.report = result
    })
  }

  // --- подписи шагов ----------------------------------------------------
  function stepLabel(name) {
    if (name === "vpn") return "VPN и TUN"
    if (name === "tgws") return "tg-ws-proxy"
    if (name === "zapret") return "zapret"
    if (name === "settings") return "автоподключение"
    if (name === "internet") return "прямой интернет"
    return String(name)
  }

  function stepMark(result) {
    if (result === "done") return "✓"
    if (result === "skipped") return "−"
    if (result === "failed") return "✕"
    return "·"
  }

  function stepColor(result) {
    if (result === "failed") return root.urgent
    if (result === "skipped") return root.warning
    return root.accent
  }

  function stepNote(step) {
    if (step.result === "skipped") {
      var reason = String(step.reason || "")
      // Самая частая причина — права на системную службу: говорим прямо.
      if (reason !== "" && reason.indexOf("прав") < 0) return "пропущено: " + reason
      return "пропущено — нужны права" + (reason !== "" ? ": " + reason : "")
    }
    return String(step.reason || "")
  }

  // --- кнопка в стиле панели --------------------------------------------
  component Pill: Rectangle {
    id: pill
    property string label: ""
    property bool danger: false
    property bool filled: false
    property bool usable: true
    property color foreground: Commons.Color.foreground
    property color accent: Commons.Color.accent
    property color urgent: Commons.Color.urgent
    property string fontFamily: Style.font.family
    signal activated()

    width: pillLabel.implicitWidth + Style.space(18)
    height: Style.space(26)
    radius: Style.cornerRadius > 0 ? Style.space(7) : 0
    opacity: pill.usable ? 1 : 0.5
    color: {
      var base = pill.danger ? pill.urgent : pill.accent
      if (pill.filled) return Qt.rgba(base.r, base.g, base.b, 0.18)
      return pillHover.containsMouse && pill.usable
        ? Qt.rgba(base.r, base.g, base.b, 0.1) : "transparent"
    }
    border.width: 1
    border.color: {
      var base = pill.danger ? pill.urgent : pill.accent
      return Qt.rgba(base.r, base.g, base.b, pill.filled ? 0.7 : 0.45)
    }

    Behavior on color { ColorAnimation { duration: Style.duration(120) } }

    Text {
      id: pillLabel
      anchors.centerIn: parent
      text: pill.label
      textFormat: Text.PlainText
      color: pill.danger ? pill.urgent : pill.accent
      font.family: pill.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: pill.filled
    }

    MouseArea {
      id: pillHover
      anchors.fill: parent
      enabled: pill.usable
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: pill.activated()
    }
  }

  // --- содержимое -------------------------------------------------------
  Column {
    id: body
    width: parent.width
    spacing: Style.space(6)

    Text {
      width: parent.width
      text: "Остановит VPN и tg-ws-proxy, попробует погасить zapret и снимет "
        + "автоподключение. Настройки, подписка и маршруты останутся."
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Row {
      spacing: Style.space(8)

      Pill {
        visible: !root.confirming
        label: root.busy ? "отключаю…" : "Отключить всё"
        danger: true
        filled: true
        usable: !root.busy
        foreground: root.foreground
        accent: root.accent
        urgent: root.urgent
        fontFamily: root.fontFamily
        onActivated: root.ask()
      }

      Pill {
        visible: root.confirming && !root.busy
        label: "Да, отключить"
        danger: true
        filled: true
        foreground: root.foreground
        accent: root.accent
        urgent: root.urgent
        fontFamily: root.fontFamily
        onActivated: root.run()
      }

      Pill {
        visible: root.confirming && !root.busy
        label: "Отмена"
        foreground: root.foreground
        accent: root.accent
        urgent: root.urgent
        fontFamily: root.fontFamily
        onActivated: root.cancel()
      }

      Pill {
        visible: root.busy
        label: "работаю…"
        usable: false
        foreground: root.foreground
        accent: root.accent
        urgent: root.urgent
        fontFamily: root.fontFamily
      }
    }

    Text {
      width: parent.width
      visible: root.confirming && !root.busy
      text: "Интернет пойдёт напрямую, без обходов. Продолжить?"
      textFormat: Text.PlainText
      color: root.warning
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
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
      visible: root.report !== null
      text: (root.report && root.report.ok === false)
        ? "выключено не всё — смотрите шаги ниже"
        : "готово — обходы остановлены"
      textFormat: Text.PlainText
      color: (root.report && root.report.ok === false) ? root.warning : root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }

    Text {
      width: parent.width
      visible: root.preview && root.report === null && root.steps.length > 0
      text: "демо: пример отчёта — действия не выполнялись"
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Repeater {
      model: root.steps
      delegate: Row {
        id: step
        required property var modelData
        required property int index
        width: parent.width
        spacing: Style.space(6)

        Text {
          width: Style.space(14)
          text: root.stepMark(String(step.modelData.result || ""))
          textFormat: Text.PlainText
          color: root.stepColor(String(step.modelData.result || ""))
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          font.bold: true
        }

        Text {
          width: Style.space(92)
          text: root.stepLabel(String(step.modelData.name || ""))
          textFormat: Text.PlainText
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }

        Text {
          width: Math.max(0, step.width - Style.space(14) - Style.space(92)
            - step.spacing * 2)
          text: root.stepNote(step.modelData)
          textFormat: Text.PlainText
          color: String(step.modelData.result || "") === "failed"
            ? root.urgent : root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          wrapMode: Text.WordWrap
        }
      }
    }
  }
}
