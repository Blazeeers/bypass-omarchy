// Мастер «Быстрая настройка»: один экран, который реально настраивает систему
// для нового пользователя — подписка → сценарий → VPN → обход DPI → автостарт.
//
// Вся работа — в бэкенде (api.wizard.quick_setup), здесь только ввод и показ
// отчёта. Это надёжнее, чем цепочка вызовов в QML, и тестируется в Python.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property bool opened: false
  property bool preview: false
  property var previewModel: null
  signal closed()
  // Совместимость с демо/логами: мастер теперь одноэкранный.
  readonly property string step: "quick"
  readonly property int stepIndex: 0
  readonly property int total: 1

  anchors.fill: parent
  visible: opened

  // --- состояние формы -------------------------------------------------
  property string subUrl: ""
  property string presetId: "just"
  property bool busy: false
  property bool done: false
  property string report: ""
  property bool reportOk: false

  readonly property var presetsList: [
    { id: "just", t: "Просто работает" },
    { id: "games", t: "Игры" },
    { id: "streams", t: "Стримы" },
    { id: "max", t: "Максимум" }
  ]

  readonly property string fontFamily: Style.font.family
  readonly property color fg: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color bg: Commons.Color.background
  readonly property color dim: Qt.darker(root.fg, 1.55)
  readonly property color hairline: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.16)

  onOpenedChanged: {
    if (root.opened) {
      root.done = false
      root.report = ""
      root.busy = false
    }
  }

  // Запуск автоматической настройки (или демо-заглушка в preview).
  function configure() {
    if (root.busy) return
    if (root.preview) {
      root.done = true
      root.reportOk = true
      root.report = "preview: настроено (демо)"
      return
    }
    root.busy = true
    root.report = ""
    Backend.invoke("wizard.quick_setup",
                   { subscription: root.subUrl, preset: root.presetId },
                   function(result, error) {
      root.busy = false
      root.done = true
      if (error) {
        root.reportOk = false
        root.report = "Ошибка: " + error
        return
      }
      var lines = []
      var steps = (result && result.steps) ? result.steps : []
      for (var i = 0; i < steps.length; i++) {
        var s = steps[i]
        lines.push((s.ok ? "✓ " : "✗ ") + root.stepName(s.id)
                   + (s.detail ? " — " + s.detail : ""))
      }
      root.reportOk = (result && result.ok === true)
      root.report = lines.join("\n")
    })
  }

  function stepName(id) {
    if (id === "subscription") return "Подписка"
    if (id === "preset") return "Сценарий маршрутов"
    if (id === "vpn") return "Подключение VPN"
    if (id === "zapret") return "Обход DPI"
    if (id === "autoconnect") return "Автозапуск"
    return String(id)
  }

  function close() { root.closed() }

  // --- фон (ловит клики) -------------------------------------------------
  Rectangle {
    anchors.fill: parent
    color: Qt.rgba(0, 0, 0, 0.5)
    MouseArea { anchors.fill: parent }
  }

  // --- карточка ---------------------------------------------------------
  Rectangle {
    anchors.centerIn: parent
    width: Math.min(Style.space(430), root.width - Style.space(32))
    height: Math.min(col.implicitHeight + Style.space(40), root.height - Style.space(32))
    radius: Style.cornerRadius > 0 ? Style.space(14) : 0
    color: root.bg
    border.width: 1
    border.color: root.hairline

    Flickable {
      anchors.fill: parent
      anchors.margins: Style.space(20)
      contentWidth: width
      contentHeight: col.implicitHeight
      clip: true
      boundsBehavior: Flickable.StopAtBounds

      Column {
        id: col
        width: parent.width
        spacing: Style.space(12)

        Text { text: "Быстрая настройка"; color: root.fg; font.bold: true
               font.family: root.fontFamily; font.pixelSize: Style.font.title }
        Text {
          width: parent.width
          text: "Вставь ссылку подписки, выбери сценарий и нажми «Настроить». "
              + "Мастер сам подключит VPN, включит обход и автозапуск. "
              + "Всё можно потом поменять во вкладке «Настройки»."
          color: root.dim; wrapMode: Text.WordWrap
          font.family: root.fontFamily; font.pixelSize: Style.font.caption
        }

        // Подписка
        Text { text: "Ссылка подписки (если ещё нет)"; color: root.dim
               font.family: root.fontFamily; font.pixelSize: Style.font.caption }
        Rectangle {
          width: parent.width; height: Style.space(38)
          radius: Style.cornerRadius > 0 ? Style.space(8) : 0
          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)
          border.width: 1; border.color: root.hairline
          TextInput {
            id: subInput
            anchors.fill: parent; anchors.leftMargin: Style.space(10)
            anchors.rightMargin: Style.space(10)
            verticalAlignment: TextInput.AlignVCenter
            color: root.fg; font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            selectByMouse: true
            text: root.subUrl
            onTextChanged: root.subUrl = text
            clip: true
            Text {
              anchors.verticalCenter: parent.verticalCenter
              visible: subInput.text.length === 0
              text: "https://…  (можно пропустить, если подписка уже задана)"
              color: root.dim; font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }

        // Сценарий
        Text { text: "Сценарий"; color: root.dim
               font.family: root.fontFamily; font.pixelSize: Style.font.caption }
        Flow {
          width: parent.width; spacing: Style.space(8)
          Repeater {
            model: root.presetsList
            delegate: Rectangle {
              required property var modelData
              readonly property bool active: root.presetId === modelData.id
              height: Style.space(30)
              width: ptext.implicitWidth + Style.space(20)
              radius: height / 2
              color: active ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.18)
                            : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)
              border.width: 1
              border.color: active ? root.accent : root.hairline
              Text { id: ptext; anchors.centerIn: parent; text: modelData.t
                     color: active ? root.accent : root.fg
                     font.family: root.fontFamily; font.pixelSize: Style.font.caption }
              MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                          onClicked: if (!root.busy && !root.done) root.presetId = modelData.id }
            }
          }
        }

        // Отчёт
        Rectangle {
          visible: root.done && root.report !== ""
          width: parent.width
          height: reportText.implicitHeight + Style.space(16)
          radius: Style.cornerRadius > 0 ? Style.space(8) : 0
          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.04)
          border.width: 1
          border.color: root.reportOk ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.5)
                                      : Qt.rgba(0.9, 0.4, 0.4, 0.6)
          Text {
            id: reportText
            anchors.left: parent.left; anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.margins: Style.space(10)
            text: root.report; color: root.fg; wrapMode: Text.WordWrap
            font.family: root.fontFamily; font.pixelSize: Style.font.caption
          }
        }

        // Кнопки
        Row {
          width: parent.width; spacing: Style.space(8)
          Rectangle {
            height: Style.space(40); width: (col.width - Style.space(8)) / 2
            radius: Style.cornerRadius > 0 ? Style.space(9) : 0
            color: root.busy ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.10)
                             : root.accent
            opacity: root.busy ? 0.7 : 1
            Text {
              anchors.centerIn: parent
              text: root.busy ? "Настраиваю…"
                  : (root.done ? (root.reportOk ? "Готово" : "Закрыть")
                               : "Настроить автоматически")
              color: root.bg; font.bold: true
              font.family: root.fontFamily; font.pixelSize: Style.font.bodySmall
            }
            MouseArea {
              anchors.fill: parent; cursorShape: Qt.PointingHandCursor
              enabled: !root.busy
              onClicked: { if (root.done) root.close(); else root.configure() }
            }
          }
          Rectangle {
            height: Style.space(40); width: (col.width - Style.space(8)) / 2
            visible: !root.done
            radius: Style.cornerRadius > 0 ? Style.space(9) : 0
            color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.06)
            border.width: 1; border.color: root.hairline
            Text { anchors.centerIn: parent; text: "Позже"
                   color: root.dim; font.family: root.fontFamily
                   font.pixelSize: Style.font.bodySmall }
            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        enabled: !root.busy; onClicked: root.close() }
          }
        }
      }
    }
  }
}
