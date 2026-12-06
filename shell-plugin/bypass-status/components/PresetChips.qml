// Компактные «Сценарии» на Главной (бывшие пресеты из настроек).
//
// Раньше сценарии жили большой карточкой в настройках с описаниями. Здесь —
// ряд чипов: один клик применяет сценарий (`preset.apply`), активный
// подсвечен, ручная правка помечена «✱». Описания остаются подсказкой в
// tooltip-строке под рядом, чтобы не занимать высоту.
//
// Источник в живом режиме — `preset.state` (список + активный снимок);
// в демо — previewModel {presets, active}. Ничего не пишет на диск само:
// запись делает агент по preset.apply.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  // Демо: { presets: [...], active: {...} } вместо запроса к агенту.
  property var previewModel: null

  property var presets: []
  property var active: ({})
  property bool busy: false
  property string busyId: ""
  property string notice: ""
  property string hint: ""

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color warning: Commons.Color.warning
  property color muted: Commons.Color.muted

  readonly property bool preview: root.previewModel !== null
    && root.previewModel !== undefined && typeof root.previewModel === "object"
  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)
  readonly property color hoverFill: Style.hoverFillFor(root.foreground, root.accent)
  readonly property color selectedFill: Style.selectedFillFor(root.foreground, root.accent)

  implicitHeight: column.implicitHeight
  implicitWidth: Style.space(280)

  Component.onCompleted: root.load()

  Connections {
    target: Backend

    function onConnectedChanged() {
      if (Backend.connected && !root.preview && root.presets.length === 0) root.load()
    }
  }

  function load() {
    if (root.preview) {
      var source = root.previewModel
      root.presets = Array.isArray(source.presets) ? source.presets : []
      root.active = (source.active && typeof source.active === "object")
        ? source.active : ({})
      return
    }
    Backend.invoke("preset.state", {}, function(result, error) {
      if (error) {
        root.notice = error
        return
      }
      if (!result || result.ok === false) {
        root.notice = String((result && result.error) || "сценарии не получены")
        return
      }
      root.presets = Array.isArray(result.presets) ? result.presets : []
      root.active = (result.active && typeof result.active === "object")
        ? result.active : ({})
    })
  }

  function isActive(id) {
    return root.active.active === true && String(root.active.id || "") === String(id)
  }

  function presetTitle(item) {
    var title = String((item && item.title) || "")
    return title !== "" ? title : String((item && item.id) || "")
  }

  function apply(id) {
    if (root.busy || id === "") return
    root.notice = ""
    if (root.preview) {
      root.active = {
        id: String(id), active: true,
        changed: root.active.changed === true && String(root.active.id || "") === String(id),
        changed_keys: String(root.active.id || "") === String(id)
          ? (Array.isArray(root.active.changed_keys) ? root.active.changed_keys : []) : []
      }
      root.notice = "демо: сценарий «" + root.presetTitle(root.find(id)) + "» выбран"
      return
    }
    root.busy = true
    root.busyId = String(id)
    Backend.invoke("preset.apply", { id: String(id) }, function(result, error) {
      root.busy = false
      root.busyId = ""
      if (error) {
        root.notice = error
        return
      }
      if (result && result.ok === false) {
        root.notice = String(result.error || "сценарий не применён")
        return
      }
      root.active = { id: String(id), active: true, changed: false, changed_keys: [] }
      root.notice = "сценарий «" + root.presetTitle(root.find(id)) + "» применён"
    })
  }

  function find(id) {
    for (var i = 0; i < root.presets.length; i++) {
      if (String(root.presets[i].id || "") === String(id)) return root.presets[i]
    }
    return null
  }

  Column {
    id: column
    width: parent.width
    spacing: Style.space(6)

    Flow {
      id: flow
      width: parent.width
      spacing: Style.space(6)

      Repeater {
        model: root.presets

        delegate: Rectangle {
          id: chip
          required property var modelData
          required property int index
          readonly property bool on: root.isActive(chip.modelData.id)
          readonly property bool changed: chip.on && root.active.changed === true

          width: chipLabel.implicitWidth + Style.space(20)
          height: Style.space(26)
          radius: height / 2
          color: chip.on ? root.selectedFill
            : (chipHover.containsMouse ? root.hoverFill : "transparent")
          border.width: 1
          border.color: chip.on
            ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.5) : root.dim
          opacity: root.busy && root.busyId !== String(chip.modelData.id) ? 0.6 : 1

          Behavior on color { ColorAnimation { duration: Style.duration(120) } }

          Text {
            id: chipLabel
            anchors.centerIn: parent
            text: root.presetTitle(chip.modelData)
              + (chip.changed ? " ✱" : "")
              + (root.busyId === String(chip.modelData.id) ? " …" : "")
            textFormat: Text.PlainText
            color: chip.on ? root.accent : root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: chip.on
          }

          MouseArea {
            id: chipHover
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onEntered: root.hint = String(chip.modelData.hint || "")
            onExited: if (root.hint === String(chip.modelData.hint || "")) root.hint = ""
            onClicked: root.apply(String(chip.modelData.id || ""))
          }
        }
      }
    }

    Text {
      width: parent.width
      visible: root.hint !== "" || root.notice !== ""
      text: root.notice !== "" ? root.notice : root.hint
      textFormat: Text.PlainText
      color: root.notice !== "" ? root.muted : root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      maximumLineCount: 2
      elide: Text.ElideRight
    }
  }
}
