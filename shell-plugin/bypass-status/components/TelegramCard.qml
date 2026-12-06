// Карточка Telegram (Ф7b, G2): готовый конфиг для Telegram Desktop.
//
// Данные — ответ `telegram.config`: режим (Xray SOCKS5 или мост tg-ws), адрес,
// маскированная ссылка `tg://proxy` и пошаговая инструкция. Ключ MTProto
// показывается отдельно: его отдаёт `telegram.secret` по явному запросу
// панели (локально, тот же пользователь) — в снапшоте и конфиге он маскирован.
// Копирование — через Quickshell.clipboardText (Wayland).
//
// `previewModel` — демо-режим: объект конфига подставляется вместо invoke.
// Ни агент, ни файлы в демо не трогаются.
pragma ComponentBehavior: Bound

import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons

Card {
  id: root

  title: "Telegram"
  icon: "✈"

  // Ответ telegram.config; пока null — карточка просит данные сама.
  property var config: null
  // Демо: готовый ответ telegram.config.
  property var previewModel: null
  property color muted: Commons.Color.muted
  property color warning: Commons.Color.warning

  property bool actionBusy: false
  property string errorText: ""
  property string copyNote: ""

  // Ключ MTProto и полная ссылка приходят отдельным методом telegram.secret;
  // в telegram.config их нет — там только маска.
  property string secret: ""
  property bool secretBusy: false
  property string secretError: ""
  property string fullTgUrl: ""

  readonly property bool preview: root.previewModel !== null
    && root.previewModel !== undefined && typeof root.previewModel === "object"
  readonly property var cfg: root.preview ? root.previewModel : (root.config || {})
  readonly property bool hasData: root.cfg.ok === true
  readonly property string mode: String(root.cfg.mode || "xray")
  readonly property bool tgws: root.mode === "tgws"
  readonly property string modeText: root.tgws ? "мост tg-ws (MTProto)" : "Xray SOCKS5"
  readonly property string socksAddress: String(root.cfg.socks_host || "127.0.0.1")
    + ":" + String(root.cfg.socks_port || 10818)
  readonly property string tgAddress: String(root.cfg.tg_host || "127.0.0.1")
    + ":" + String(root.cfg.tg_port || 1443)
  readonly property string tgUrl: String(root.cfg.tg_url || "")
  readonly property bool secretConfigured: root.cfg.secret_configured === true
  readonly property var instructions: Array.isArray(root.cfg.instructions)
    ? root.cfg.instructions : []

  Component.onCompleted: {
    if (root.preview) {
      // Демо: Backend не зовём, ключ берём из previewModel, если он там есть.
      if (root.previewModel.secret) root.secret = String(root.previewModel.secret)
      if (root.previewModel.full_tg_url) root.fullTgUrl = String(root.previewModel.full_tg_url)
    } else if (!root.hasData) {
      root.load()
    }
  }

  // --- данные -----------------------------------------------------------
  function load() {
    if (root.actionBusy) return
    root.actionBusy = true
    root.errorText = ""
    Backend.invoke("telegram.config", {}, function(result, error) {
      root.actionBusy = false
      if (error) {
        root.errorText = error
        return
      }
      if (!result || typeof result !== "object" || result.ok === false) {
        root.errorText = "конфиг не получен" + (result && result.error
          ? ": " + String(result.error) : "")
        return
      }
      root.config = result
      // В мосте tg-ws ключ нужен для настройки — подтягиваем сразу.
      if (root.hasData && root.tgws && root.secretConfigured) root.loadSecret()
    })
  }

  function loadSecret() {
    if (root.preview || root.secretBusy) return
    root.secretBusy = true
    root.secretError = ""
    Backend.invoke("telegram.secret", {}, function(result, error) {
      root.secretBusy = false
      if (error) {
        root.secretError = String(error)
        return
      }
      if (!result || result.ok !== true || !result.secret) {
        root.secretError = (result && result.error)
          ? String(result.error) : "ключ не получен"
        return
      }
      root.secret = String(result.secret)
      root.fullTgUrl = String(result.tg_url || "")
      root.secretError = ""
    })
  }

  function copy(text) {
    var value = String(text || "")
    if (value === "") return
    Quickshell.clipboardText = value
    root.copyNote = "скопировано: " + value
  }

  // --- адрес с кнопкой «копировать» -------------------------------------
  component AddressRow: Row {
    id: row
    property string label: ""
    property string address: ""
    property color foreground: Commons.Color.foreground
    property color muted: Commons.Color.muted
    property color accent: Commons.Color.accent
    property string fontFamily: Style.font.family
    signal copyRequested()

    width: parent.width
    spacing: Style.space(6)

    Text {
      id: rowLabel
      width: Style.space(62)
      text: row.label
      textFormat: Text.PlainText
      color: row.muted
      font.family: row.fontFamily
      font.pixelSize: Style.font.caption
    }

    Text {
      id: rowValue
      width: Math.max(0, row.width - rowLabel.width
        - copyButton.width - row.spacing * 2)
      text: row.address
      textFormat: Text.PlainText
      color: row.foreground
      font.family: row.fontFamily
      font.pixelSize: Style.font.bodySmall
      elide: Text.ElideRight
    }

    Rectangle {
      id: copyButton
      width: copyLabel.implicitWidth + Style.space(14)
      height: Style.space(22)
      radius: Style.cornerRadius > 0 ? Style.space(6) : 0
      color: copyHover.containsMouse ? Style.hoverFillFor(row.foreground, row.accent)
        : "transparent"
      border.width: 1
      border.color: Qt.rgba(row.accent.r, row.accent.g, row.accent.b, 0.45)

      Text {
        id: copyLabel
        anchors.centerIn: parent
        text: "копировать"
        textFormat: Text.PlainText
        color: row.accent
        font.family: row.fontFamily
        font.pixelSize: Style.font.caption
      }

      MouseArea {
        id: copyHover
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: row.copyRequested()
      }
    }
  }

  // --- содержимое -------------------------------------------------------
  Column {
    id: body
    width: parent.width
    spacing: Style.space(6)

    Text {
      width: parent.width
      visible: root.actionBusy
      text: "читаю конфиг…"
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
    }

    Text {
      width: parent.width
      visible: root.errorText !== ""
      text: root.errorText
      textFormat: Text.PlainText
      color: root.warning
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: !root.hasData && !root.actionBusy && root.errorText === ""
      text: "Конфиг ещё не получен."
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.hasData
      text: "режим: " + root.modeText
      textFormat: Text.PlainText
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }

    // SOCKS5 Xray полезен всегда: даже при мосте tg-ws это запасной путь.
    AddressRow {
      visible: root.hasData
      label: "SOCKS5"
      address: root.socksAddress
      foreground: root.foreground
      muted: root.muted
      accent: root.accent
      fontFamily: root.fontFamily
      onCopyRequested: root.copy(root.socksAddress)
    }

    AddressRow {
      visible: root.hasData && root.tgws
      label: "MTProto"
      address: root.tgAddress
      foreground: root.foreground
      muted: root.muted
      accent: root.accent
      fontFamily: root.fontFamily
      onCopyRequested: root.copy(root.tgAddress)
    }

    Text {
      width: parent.width
      visible: root.hasData && root.tgws
      text: root.secret !== ""
        ? "ключ показан ниже (из ~/.config/TgWsProxy/config.json)"
        : (root.secretConfigured
          ? "секрет настроен, ключ ещё не загружен"
          : "секрет не найден — запустите tg-ws-proxy, он создаст его сам")
      textFormat: Text.PlainText
      color: (root.secret !== "" || root.secretConfigured) ? root.dim : root.warning
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.hasData && root.tgws && root.secretConfigured && root.secretBusy
      text: "читаю ключ…"
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
    }

    AddressRow {
      visible: root.hasData && root.tgws && root.secret !== ""
      label: "Ключ"
      address: root.secret
      foreground: root.foreground
      muted: root.muted
      accent: root.accent
      fontFamily: root.fontFamily
      onCopyRequested: root.copy(root.secret)
    }

    Text {
      width: parent.width
      visible: root.hasData && root.tgws && root.secret === ""
        && root.secretError !== ""
      text: root.secretError
      textFormat: Text.PlainText
      color: root.warning
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    // Полная ссылка с реальным ключом — её и вставлять в Telegram.
    AddressRow {
      visible: root.hasData && root.fullTgUrl !== ""
      label: "Ссылка"
      address: root.fullTgUrl
      foreground: root.foreground
      muted: root.muted
      accent: root.accent
      fontFamily: root.fontFamily
      onCopyRequested: root.copy(root.fullTgUrl)
    }

    // Маскированная ссылка — запасной вариант, пока ключ не загружен.
    Text {
      width: parent.width
      visible: root.hasData && root.tgUrl !== "" && root.fullTgUrl === ""
      text: root.tgUrl
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WrapAnywhere
    }

    // --- инструкция ----------------------------------------------------
    Column {
      width: parent.width
      visible: root.hasData && root.instructions.length > 0
      spacing: Style.space(3)

      Text {
        width: parent.width
        text: "Как подключить"
        textFormat: Text.PlainText
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
      }

      Repeater {
        model: root.instructions

        delegate: Row {
          id: step
          required property var modelData
          required property int index
          width: parent.width
          spacing: Style.space(6)

          Text {
            width: Style.space(16)
            text: String(step.index + 1) + "."
            textFormat: Text.PlainText
            color: root.accent
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }

          Text {
            width: Math.max(0, step.width - Style.space(16) - step.spacing)
            text: String(step.modelData)
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }
        }
      }
    }

    Text {
      width: parent.width
      visible: root.copyNote !== ""
      text: root.copyNote
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }

    Rectangle {
      visible: !root.preview && (!root.hasData || root.errorText !== "")
      width: retryLabel.implicitWidth + Style.space(18)
      height: Style.space(24)
      radius: Style.cornerRadius > 0 ? Style.space(7) : 0
      color: retryHover.containsMouse ? Style.hoverFillFor(root.foreground, root.accent)
        : "transparent"
      border.width: 1
      border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.5)

      Text {
        id: retryLabel
        anchors.centerIn: parent
        text: root.actionBusy ? "получаю…" : "Получить конфиг"
        textFormat: Text.PlainText
        color: root.accent
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      MouseArea {
        id: retryHover
        anchors.fill: parent
        enabled: !root.actionBusy
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: root.load()
      }
    }
  }
}
