// Мастер первого запуска (Ф5b): восемь шагов поверх панели.
//
// Состояние и переходы — в lib/omavpn_core/wizard.py; здесь только показ и
// вызовы wizard.status/next/back/skip/finish/reset. Шаг «Стратегия»
// пропустить нельзя — кнопка «Пропустить» на нём скрыта.
//
// preview: true — демо без invoke: шаги листаются локально, Backend не
// зовётся, настройки и агент не трогаются.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property bool opened: false
  property bool preview: false
  // {ok, step, index, total, steps, done, skipped, needed, finished}
  property var previewModel: null

  property string step: "transfer"
  property int stepIndex: 0
  property int total: 8
  property var steps: ["transfer", "components", "vpn", "telegram",
                       "profiles", "strategy", "verify", "autostart"]
  property var doneSteps: []
  property var skippedSteps: []
  property bool needed: true
  property bool finished: false
  property string errorText: ""

  signal closed()

  // Заголовки и описания шагов. Идентификаторы — из wizard.STEPS.
  readonly property var meta: ({
    transfer: {
      title: "Перенос настроек",
      desc: "Вставьте JSON файла переноса из другого профиля или пропустите "
        + "шаг: текущие настройки останутся как есть."
    },
    components: {
      title: "Компоненты",
      desc: "Проверим sing-box, zapret и tg-ws-proxy. Недостающее поставим "
        + "после мастера, ничего не ломая."
    },
    vpn: {
      title: "VPN и подписка",
      desc: "Импорт подписки и подбор ближайшего сервера. Если уже настроено — "
        + "пропустите, ничего не изменится."
    },
    telegram: {
      title: "Telegram",
      desc: "Проверим маршрут Telegram и локальный прокси, без лишних "
        + "перезапусков канала."
    },
    profiles: {
      title: "Профили",
      desc: "Включите наборы маршрутов для игр, стримов и загрузок. Сейчас их "
        + "можно не трогать — добавите позже."
    },
    strategy: {
      title: "Стратегия",
      desc: "Решите, что идёт через VPN, а что — через обход DPI. Подбор "
        + "стратегии пропустить нельзя: без него обход не работает."
    },
    verify: {
      title: "Проверки",
      desc: "Прогоним YouTube, Discord и Telegram и покажем результат по "
        + "каждому пункту."
    },
    autostart: {
      title: "Автозапуск",
      desc: "Включите агент при входе в систему — и обход будет подниматься "
        + "сам. Это последний шаг."
    }
  })
  readonly property var currentMeta: root.meta[String(root.step)]
    || ({ title: "Мастер настройки", desc: "" })

  readonly property bool canBack: !root.finished && root.stepIndex > 0
  readonly property bool canSkip: !root.finished && root.step !== "strategy"
  readonly property bool lastStep: root.stepIndex >= root.total - 1

  readonly property string fontFamily: Style.font.family
  readonly property color fg: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color muted: Commons.Color.muted
  readonly property color dim: Qt.darker(root.fg, 1.55)
  readonly property color hairline: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.14)

  visible: root.opened
  onOpenedChanged: {
    if (root.opened) root.refresh()
  }
  Component.onCompleted: root.refresh()

  // --- переходы ---------------------------------------------------------
  function refresh() {
    root.errorText = ""
    if (root.preview) {
      root.applyPreview()
      return
    }
    Backend.invoke("wizard.status", {}, function(result, error) {
      if (error) {
        root.errorText = error
        return
      }
      if (result && result.ok === false) {
        root.errorText = String(result.error || "состояние мастера не получено")
        return
      }
      root.applyReport(result)
    })
  }

  function applyReport(report) {
    if (!report || typeof report !== "object") return
    if (Array.isArray(report.steps) && report.steps.length > 0) root.steps = report.steps
    if (report.step !== undefined && report.step !== null) root.step = String(report.step)
    root.stepIndex = Number(report.index || 0)
    root.total = Number(report.total || root.steps.length || 8)
    root.doneSteps = Array.isArray(report.done) ? report.done : []
    root.skippedSteps = Array.isArray(report.skipped) ? report.skipped : []
    if (typeof report.needed === "boolean") root.needed = report.needed
    root.finished = report.finished === true
  }

  function applyPreview() {
    var model = root.previewModel
    if (!model || typeof model !== "object") return
    root.applyReport(model)
    console.log("Wizard preview: step=" + root.step + " " + (root.stepIndex + 1)
      + "/" + root.total + " done=" + root.doneSteps.length
      + " skipped=" + root.skippedSteps.length)
  }

  function localAdvance() {
    var list = root.steps
    var done = root.doneSteps.slice()
    if (done.indexOf(String(root.step)) < 0) done.push(String(root.step))
    root.doneSteps = done
    if (root.stepIndex >= list.length - 1) {
      root.finished = true
      root.needed = false
      root.close()
      return
    }
    root.stepIndex = root.stepIndex + 1
    root.step = String(list[root.stepIndex])
  }

  function goNext() {
    if (root.finished) return
    root.errorText = ""
    if (root.preview) {
      root.localAdvance()
      return
    }
    var current = root.step
    Backend.invoke("wizard.next", { step: current }, function(result, error) {
      if (error) {
        root.errorText = error
        return
      }
      if (result && result.ok === false) {
        root.errorText = String(result.error || "шаг не принят")
        return
      }
      root.applyReport(result)
      if (root.finished) root.close()
    })
  }

  function goBack() {
    if (!root.canBack) return
    root.errorText = ""
    if (root.preview) {
      root.stepIndex = root.stepIndex - 1
      root.step = String(root.steps[root.stepIndex])
      return
    }
    var current = root.step
    Backend.invoke("wizard.back", { step: current }, function(result, error) {
      if (error) {
        root.errorText = error
        return
      }
      if (result && result.ok === false) {
        root.errorText = String(result.error || "назад нельзя")
        return
      }
      root.applyReport(result)
    })
  }

  function doSkip() {
    if (!root.canSkip) return
    root.errorText = ""
    if (root.preview) {
      var skipped = root.skippedSteps.slice()
      if (skipped.indexOf(String(root.step)) < 0) skipped.push(String(root.step))
      root.skippedSteps = skipped
      root.localAdvance()
      return
    }
    var current = root.step
    Backend.invoke("wizard.skip", { step: current }, function(result, error) {
      if (error) {
        root.errorText = error
        return
      }
      if (result && result.ok === false) {
        root.errorText = String(result.error || "шаг нельзя пропустить")
        return
      }
      root.applyReport(result)
      if (root.finished) root.close()
    })
  }

  function close() {
    root.opened = false
    root.closed()
  }

  function stepColor(index) {
    if (index === root.stepIndex) return root.accent
    var id = String(root.steps[index])
    if (root.doneSteps.indexOf(id) >= 0) return Qt.rgba(root.accent.r, root.accent.g,
                                                       root.accent.b, 0.65)
    if (root.skippedSteps.indexOf(id) >= 0) return root.muted
    return root.hairline
  }

  function stepLabel(index) {
    var item = root.meta[String(root.steps[index])]
    return item ? String(item.title) : String(root.steps[index])
  }

  // --- кнопка мастера ---------------------------------------------------
  component WizardButton: Rectangle {
    id: button
    property string label: ""
    property bool primary: false
    signal activated()

    implicitWidth: Math.max(Style.space(72), buttonLabel.implicitWidth + Style.space(20))
    implicitHeight: Style.space(28)
    width: implicitWidth
    height: implicitHeight
    radius: Style.cornerRadius > 0 ? Style.space(7) : 0
    color: button.primary ? Style.selectedFillFor(Commons.Color.foreground, Commons.Color.accent)
      : (buttonHover.containsMouse
         ? Style.hoverFillFor(Commons.Color.foreground, Commons.Color.accent)
         : "transparent")
    border.width: button.primary ? 0 : 1
    border.color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g,
                          Commons.Color.foreground.b, 0.16)

    Behavior on color { ColorAnimation { duration: Style.duration(120) } }

    Text {
      id: buttonLabel
      anchors.centerIn: parent
      text: button.label
      textFormat: Text.PlainText
      color: button.primary ? Commons.Color.accent : Commons.Color.foreground
      font.family: Style.font.family
      font.pixelSize: Style.font.bodySmall
      font.bold: button.primary
    }

    MouseArea {
      id: buttonHover
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: button.activated()
    }
  }

  // --- фон и содержимое -------------------------------------------------
  Rectangle {
    anchors.fill: parent
    color: Commons.Color.background
    border.width: 0
  }

  Column {
    id: content
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    anchors.bottom: footer.top
    anchors.margins: Style.space(16)
    anchors.bottomMargin: Style.space(10)
    spacing: Style.space(10)

    Item {
      width: parent.width
      height: Math.max(headerTitle.implicitHeight, headerStep.implicitHeight)

      Text {
        id: headerTitle
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        text: "Мастер настройки"
        textFormat: Text.PlainText
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.title
        font.bold: true
      }

      Text {
        id: headerStep
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        text: "шаг " + Math.min(root.stepIndex + 1, root.total) + " из " + root.total
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }
    }

    Row {
      spacing: Style.space(5)

      Repeater {
        model: root.total

        delegate: Rectangle {
          id: dot
          required property int index
          width: dot.index === root.stepIndex ? Style.space(18) : Style.space(7)
          height: Style.space(7)
          radius: height / 2
          color: root.stepColor(dot.index)

          Behavior on width { NumberAnimation { duration: Style.duration(180) } }
          Behavior on color { ColorAnimation { duration: Style.duration(180) } }
        }
      }
    }

    Text {
      width: parent.width
      text: String(root.currentMeta.title)
      textFormat: Text.PlainText
      color: root.accent
      font.family: root.fontFamily
      font.pixelSize: Style.font.iconLarge
      font.bold: true
    }

    Text {
      width: parent.width
      text: String(root.currentMeta.desc)
      textFormat: Text.PlainText
      color: root.fg
      opacity: 0.9
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.step === "strategy"
      text: "Стратегию нельзя пропустить — выберите сценарий в настройках "
        + "после мастера."
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.errorText !== ""
      text: root.errorText
      textFormat: Text.PlainText
      color: Commons.Color.urgent
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }
  }

  Row {
    id: footer
    anchors.right: parent.right
    anchors.bottom: parent.bottom
    anchors.margins: Style.space(16)
    spacing: Style.space(8)

    WizardButton {
      label: "Назад"
      visible: root.canBack
      onActivated: root.goBack()
    }

    WizardButton {
      label: "Пропустить"
      visible: root.canSkip
      onActivated: root.doSkip()
    }

    WizardButton {
      label: root.lastStep ? "Готово" : "Далее"
      primary: true
      onActivated: root.goNext()
    }
  }
}
