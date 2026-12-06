// Карточка профиля (Ф3b): имя, вид, маршрут, домены и тумблер.
//
// Профиль — набор доменных маршрутов (lib/omavpn_core/profiles.py), а не
// второй туннель. Тумблер включает и снимает его через Backend.invoke
// (profile.apply / profile.remove); ответ ok=false показывается строкой под
// доменами, а не молча.
//
// process_only — профиль, которому нужен process_name в build_singbox: его
// шаблон виден, но apply вернёт unsupported_process_rules, поэтому тумблер
// выключен и стоит честная пометка, а не «нажми — и заработает».
//
// preview: демо-режим — тумблер меняет только previewEnabled, агент не
// вызывается. Правка и удаление карточке не принадлежат: наружу уходят
// editRequested/deleteRequested, решение принимает страница.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Card {
  id: root

  property var profile: ({})
  property bool preview: false
  // Внешний лок: диалог удаления/правки или действие другого профиля.
  property bool busy: false
  property color warning: Commons.Color.warning
  property color muted: Commons.Color.muted

  // Изменение применено (демо — локально, агент — после ответа API).
  signal changed(string id, bool enabled)
  signal editRequested(string id)
  signal deleteRequested(string id)

  property string actionError: ""
  property bool actionBusy: false
  property bool previewEnabled: false

  readonly property string profileId: String(root.profile.id || "")
  readonly property string kind: String(root.profile.kind || "")
  readonly property string path: String(root.profile.path || "")
  readonly property bool processOnly: root.profile.process_only === true
  readonly property bool builtin: root.profile.builtin === true
  readonly property bool profileEnabled: root.preview
    ? root.previewEnabled : root.profile.enabled === true
  readonly property var domains: Array.isArray(root.profile.domains)
    ? root.profile.domains : []
  readonly property bool locked: root.busy || root.actionBusy

  title: String(root.profile.name || "профиль")
  icon: root.kindGlyph(root.kind)

  readonly property string metaText: root.kindLabel(root.kind) + " · "
    + root.pathLabel(root.path) + (root.builtin ? " · из шаблона" : "")
  readonly property string domainsText: {
    var list = root.domains
    if (list.length === 0) {
      return root.processOnly ? "только процессные правила" : "домены не заданы"
    }
    var shown = []
    for (let i = 0; i < Math.min(3, list.length); i++) shown.push(String(list[i]))
    var text = shown.join(" · ")
    if (list.length > 3) text += " +" + (list.length - 3)
    return text
  }
  readonly property string toggleText: {
    if (root.processOnly) return "недоступно"
    if (root.actionBusy) return root.profileEnabled ? "выключаю…" : "включаю…"
    return root.profileEnabled ? "включён" : "выключен"
  }

  function kindGlyph(value) {
    if (value === "game") return "◈"
    if (value === "stream") return "▷"
    if (value === "voice") return "◎"
    if (value === "video") return "▣"
    if (value === "launcher") return "⌷"
    return "◇"
  }

  function kindLabel(value) {
    if (value === "game") return "игра"
    if (value === "stream") return "стрим"
    if (value === "voice") return "голос"
    if (value === "video") return "видео"
    if (value === "launcher") return "лаунчер"
    return value !== "" ? value : "профиль"
  }

  function pathLabel(value) {
    if (value === "proxy") return "через туннель"
    if (value === "direct") return "напрямую"
    return value !== "" ? value : "маршрут не задан"
  }

  function toggleEnabled() {
    if (root.locked || root.processOnly) return
    var target = !root.profileEnabled
    root.actionError = ""
    if (root.preview) {
      root.previewEnabled = target
      root.changed(root.profileId, target)
      return
    }
    root.actionBusy = true
    Backend.invoke(target ? "profile.apply" : "profile.remove", { id: root.profileId },
      function(result, error) {
        root.actionBusy = false
        if (error) {
          root.actionError = error
          return
        }
        if (result && result.ok === false) {
          let code = String(result.error || "")
          root.actionError = code === "unsupported_process_rules"
            ? "нужны процессные правила — недоступно"
            : (code !== "" ? code : "профиль не изменён")
          return
        }
        root.changed(root.profileId, target)
      })
  }

  Component.onCompleted: root.previewEnabled = root.profile.enabled === true

  Column {
    width: parent.width
    spacing: Style.space(6)

    Text {
      width: parent.width
      text: root.metaText
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }

    Text {
      width: parent.width
      text: root.domainsText
      textFormat: Text.PlainText
      color: root.domains.length > 0 ? root.foreground : root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      elide: Text.ElideRight
    }

    Text {
      width: parent.width
      visible: root.processOnly
      text: "процессные правила — недоступно: нужен process_name, доменного "
        + "маршрута у этого профиля нет"
      textFormat: Text.PlainText
      color: root.warning
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.actionError !== ""
      text: root.actionError
      textFormat: Text.PlainText
      color: root.urgent
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Item {
      width: parent.width
      height: Style.space(22)

      Rectangle {
        id: track
        x: 0
        anchors.verticalCenter: parent.verticalCenter
        width: Style.space(34)
        height: Style.space(18)
        radius: height / 2
        color: root.profileEnabled
          ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.55)
          : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.12)
        border.width: 1
        border.color: root.profileEnabled
          ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.80) : root.hairline
        opacity: root.processOnly ? 0.45 : 1

        Behavior on color { ColorAnimation { duration: Style.duration(140) } }

        Rectangle {
          id: knob
          y: (parent.height - height) / 2
          width: Style.space(14)
          height: Style.space(14)
          radius: height / 2
          x: root.profileEnabled ? parent.width - width - Style.space(2) : Style.space(2)
          color: root.profileEnabled ? root.accent : root.foreground

          Behavior on x {
            NumberAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic }
          }
        }

        MouseArea {
          anchors.fill: parent
          hoverEnabled: true
          enabled: !root.locked && !root.processOnly
          cursorShape: Qt.PointingHandCursor
          onClicked: root.toggleEnabled()
        }
      }

      Text {
        id: toggleLabel
        anchors.left: track.right
        anchors.leftMargin: Style.space(8)
        anchors.verticalCenter: parent.verticalCenter
        text: root.toggleText
        textFormat: Text.PlainText
        color: root.processOnly ? root.muted : (root.profileEnabled ? root.accent : root.dim)
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Row {
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(12)

        Text {
          text: "изменить"
          textFormat: Text.PlainText
          color: editHover.containsMouse ? root.accent : root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption

          MouseArea {
            id: editHover
            anchors.fill: parent
            hoverEnabled: true
            enabled: !root.locked
            cursorShape: Qt.PointingHandCursor
            onClicked: root.editRequested(root.profileId)
          }
        }

        Text {
          text: "удалить"
          textFormat: Text.PlainText
          color: deleteHover.containsMouse ? root.urgent : root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption

          MouseArea {
            id: deleteHover
            anchors.fill: parent
            hoverEnabled: true
            enabled: !root.locked
            cursorShape: Qt.PointingHandCursor
            onClicked: root.deleteRequested(root.profileId)
          }
        }
      }
    }
  }
}
