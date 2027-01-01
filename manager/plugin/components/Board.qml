pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as C
import qs.Commons

Flickable {
    id: board
    required property var host
    property bool expanded: false
    property int tab: 0
    property string focusNode: "session"
    readonly property bool degraded: dataView.state === "degraded"
    readonly property var sub: dataView.subscription || ({})
    function caption(id) {
        return ({"session":"Сеанс","executor":"Движок","http_path":"Проверка HTTP"})[id] || id
    }
    function metric(n) {
        return ({"running":"работает","ready":"готов","verified":"путь проверен","inactive":"не активен","stopped":"остановлен","unknown":"нет данных","degraded":"есть сбой"})[n] || n || "—"
    }
    signal expand()
    readonly property var dataView: host.snap
    readonly property bool live: dataView.state === "running"
    readonly property color ink: host.tintForeground
    readonly property color accent: host.level === "degraded" ? host.warningColor : host.accentColor
    readonly property var listing: (tab === 1 ? dataView.profiles : dataView.nodes) || ({})
    contentHeight: stack.height
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    C.ScrollBar.vertical: C.ScrollBar {}

    function clearInput() { source.clear(); confirm.checked = false; remember.checked = false }
    readonly property string query: ["","","","rules","modules","flows","history",""][tab]
    readonly property var info: host.category === query ? host.extra : ({})
    function reload() {
        if (query) host.execute(query)
        else host.request("details")
    }
    onTabChanged: {
        contentY = 0
        clearInput()
        host.notice = ""
        if (query) reload()
    }
    Timer {
        interval: 5000
        running: board.visible && board.expanded && (board.tab === 5 || board.tab === 6)
        repeat: true
        onTriggered: if (!board.host.refreshing) board.reload()
    }
    component Label: Text {
        color: board.ink
        font.pixelSize: Style.space(14)
        textFormat: Text.PlainText
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
    }
    component Chip: C.Button {
        id: chip
        property bool filled: false
        implicitHeight: Style.space(40)
        contentItem: Label {
            text: chip.text
            horizontalAlignment: Text.AlignHCenter
            font.bold: chip.filled
            color: chip.filled ? board.host.cutoutColor : board.ink
        }
        background: Rectangle {
            radius: Style.space(9)
            color: chip.filled ? board.accent : Qt.alpha(board.ink, chip.hovered ? 0.15 : 0.07)
            Behavior on color { ColorAnimation { duration: 130 } }
        }
        opacity: !enabled ? 0.48 : down ? 0.75 : 1
    }
    Column {
        id: stack
        width: board.width
        spacing: Style.space(12)
        Label {
            text: "ОБХОДЫ    /    BYPASS MANAGER"
            font.letterSpacing: 1.6
            font.pixelSize: Style.space(11)
            opacity: 0.75
        }
        Rectangle {
            width: parent.width
            height: Style.space(106)
            radius: Style.space(15)
            color: Qt.alpha(board.accent, 0.09)
            border.color: Qt.alpha(board.accent, 0.24)
            StatusIcon {
                id: shield
                anchors.left: parent.left
                anchors.leftMargin: Style.space(18)
                anchors.verticalCenter: parent.verticalCenter
                size: Style.space(46)
                level: board.host.level
                busy: board.host.busy
                foreground: board.ink
                accent: board.accent
                urgent: board.host.tintUrgent
                warning: board.host.warningColor
                muted: board.host.mutedColor
                cutout: board.host.cutoutColor
            }
            Column {
                anchors.left: shield.right
                anchors.leftMargin: Style.space(16)
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(5)
                Label {
                    width: parent.width
                    font.pixelSize: Style.space(21)
                    font.bold: true
                    text: board.host.busy ? "Выполняю…" : board.live ? "Сеанс запущен"
                        : board.dataView.state === "stopped" ? "Сеанс остановлен"
                        : board.host.stale ? "Нет связи" : "Переходное состояние"
                }
                Label {
                    width: parent.width
                    text: board.host.stale ? "Проверьте запуск ядра" : board.live && board.dataView.listen && board.host.level === "ok" ? (board.dataView.protocol || "") + "  " + board.dataView.listen : board.host.level === "degraded"
                        ? "Проверьте диагностику" : "Ядро готово"
                    opacity: 0.74
                }
            }
        }
        Label {
            width: parent.width
            visible: text.length > 0
            text: board.dataView.error || ""
            color: board.host.warningColor
            wrapMode: Text.Wrap
            elide: Text.ElideNone
        }
        Row {
            width: parent.width
            spacing: Style.space(8)
            Chip {
                width: (parent.width - parent.spacing) / 2
                filled: true
                enabled: !board.host.refreshing && (board.live || board.degraded || board.dataView.state === "stopped")
                text: board.degraded ? "Остановить после сбоя" : board.live ? "Остановить" : "Запустить"
                onClicked: board.host.request(board.live || board.degraded ? "stop" : "start")
            }
            Chip {
                width: (parent.width - parent.spacing) / 2
                text: board.expanded ? "Обновить" : "Управление  ↗"
                onClicked: board.expanded ? board.reload() : board.expand()
            }
        }
        Grid {
            columns: 4
            visible: board.expanded
            width: parent.width
            spacing: Style.space(6)
            Repeater {
                model: ["Система", "Профили", "Серверы", "Правила", "Модули", "Потоки", "История", "Импорт"]
                Chip {
                    required property int index
                    required property string modelData
                    width: (stack.width - Style.space(18)) / 4
                    text: modelData
                    filled: board.tab === index
                    enabled: !board.host.refreshing
                    onClicked: { if (board.tab === index) board.reload(); else board.tab = index }
                }
            }
        }
        Repeater {
            model: !board.expanded || board.tab > 2 ? [] : board.tab === 0 ?
                [["Хранилище","storage"],["Настройки","config"],["Исполнитель","worker"],["Сеанс","session"]]
                : board.listing.items || []
            Chip {
                id: itemButton
                required property var modelData
                width: stack.width
                readonly property var flag: board.tab === 0 ? board.dataView[modelData[1]] : null
                text: board.tab === 0 ? modelData[0] + "    ·    " + (flag === true ? "готово" : flag === false ? "не готово" : "нет данных")
                    : (modelData.pending ? "После перезапуска   ·   " : modelData.active ? "✓   " : "") + modelData.name
                enabled: board.tab !== 0 && !board.host.refreshing && !!board.listing.rev && (board.tab === 1 || !!board.listing.catalog)
                onClicked: board.host.request(board.tab === 1 ? "apply" : "select",
                    [modelData.id, board.listing.rev, board.listing.catalog || ""])
            }
        }
        Label {
            width: parent.width
            visible: board.expanded && board.tab > 0 && board.tab < 3 && !(board.listing.items || []).length
            text: board.listing.error || (board.listing.items ? "Список пуст" : "Нет данных")
        }
        Label {
            width: stack.width
            visible: board.expanded && text.length > 0
            wrapMode: Text.Wrap
            elide: Text.ElideNone
            text: board.host.notice || (board.host.refreshing && board.host.category === "import" && board.tab === 7 && !board.host.extra.count ? "Подождите…" : "")
            color: board.accent
        }
        Column {
            width: stack.width
            visible: board.expanded && board.tab === 0
            spacing: Style.space(8)
            Label {
                width: stack.width
                visible: board.live
                text: board.dataView.tun === true ? "TUN активен" : board.dataView.tun === false
                    ? "TUN выключен. Настройте прокси в приложении." : "Состояние TUN неизвестно"
                wrapMode: Text.Wrap
                elide: Text.ElideNone
            }
            Label {
                text: "ПУТЬ СОЕДИНЕНИЯ    /    " + (board.dataView.graph?.generation ?? "—")
                font.letterSpacing: 1.1
                font.pixelSize: Style.space(11)
                opacity: 0.8
            }
            Repeater {
                model: board.dataView.graph?.edges || []
                Row {
                    id: edge
                    required property var modelData
                    width: stack.width
                    spacing: Style.space(4)
                    Repeater {
                        model: [edge.modelData.from,"→",edge.modelData.to]
                        Chip {
                            required property string modelData
                            width: modelData === "→" ? Style.space(30) : (stack.width - Style.space(38))/2
                            text: board.caption(modelData)
                            enabled: modelData !== "→"
                            filled: board.focusNode === modelData
                            onClicked: board.focusNode = modelData
                        }
                    }
                }
            }
            Label {
                width: stack.width
                wrapMode: Text.Wrap
                elide: Text.ElideNone
                text: {
                    const node = (board.dataView.graph?.nodes || []).find(n => n.id === board.focusNode)
                    const detail = board.focusNode === "executor" ? [board.dataView.engine,board.dataView.listen].filter(Boolean).join("   ")
                        : board.focusNode === "http_path" ? (board.dataView.path || "") : ""
                    return board.caption(board.focusNode) + "   ·   " + board.metric(node?.state) + "    " + detail
                }
            }
            Chip {
                width: stack.width
                text: board.live ? "Перезапустить сеанс" : "Добавить серверы"
                enabled: !board.host.refreshing
                onClicked: { if (board.live) board.host.request("restart"); else board.tab = 7 }
            }
        }
        Column {
            width: stack.width
            spacing: Style.space(8)
            visible: board.expanded && board.tab === 3
            Label { text: "Захват трафика   /   " + (board.info.capture || "—") }
            Row {
                spacing: Style.space(6)
                Repeater {
                    model: ["SOCKS5","TUN · правила","TUN · всё"]
                    Chip {
                        required property int index
                        required property string modelData
                        width: (stack.width - Style.space(12))/3
                        text: modelData
                        enabled: board.dataView.state === "stopped" && !board.host.refreshing && (index === 0 || board.dataView.tunAvailable === true)
                        filled: board.info.capture === ["existing_proxy","tun_split","tun_full"][index]
                        onClicked: board.host.execute("configure",["capture",["existing_proxy","tun_split","tun_full"][index]])
                    }
                }
            }
            Label {
                width: stack.width
                wrapMode: Text.Wrap
                elide: Text.ElideNone
                visible: !board.dataView.tunAvailable
                text: "Для TUN нужен подготовленный Linux-демон и /dev/net/tun."
            }
            Label { text: "Автоматизация   /   " + (board.info.mode || "—") }
            Row {
                spacing: Style.space(6)
                Repeater {
                    model: ["Вручную","По профилю","Автоматически"]
                    Chip {
                        required property int index
                        required property string modelData
                        width: (stack.width - Style.space(12))/3
                        enabled: !board.host.refreshing
                        text: modelData
                        filled: ["manual","profile","automatic"][index] === board.info.mode
                        onClicked: board.host.execute("configure",[["manual","profile","automatic"][index]])
                    }
                }
            }
            Label { text: "Правила маршрутизации" }
            Repeater {
                model: [""].concat(board.info.names || [])
                Chip {
                    required property string modelData
                    width: stack.width
                    text: modelData || "Без профиля правил"
                    filled: modelData === (board.info.active || "")
                    enabled: !board.host.refreshing
                    onClicked: board.host.execute("configure",[modelData])
                }
            }
            C.TextField { id: titleField; width: stack.width; placeholderText: "Новый профиль, например work" }
            C.TextField { id: domains; width: stack.width; placeholderText: "Домены через запятую" }
            C.ComboBox { id: route; width: stack.width; model: ["auto","vpn","direct","zapret","tgws"] }
            Chip {
                width: stack.width
                text: "Создать и применить"
                enabled: !board.host.refreshing && !!titleField.text && !!domains.text
                onClicked: board.host.execute("configure",[titleField.text,domains.text,route.currentText])
            }
        }
        Column {
            visible: board.expanded && board.tab === 4
            spacing: Style.space(6)
            width: stack.width
            C.ComboBox { id: packageId; width: stack.width; model: ["zapret2","tg-ws-proxy"] }
            C.TextField { id: kit; width: stack.width; placeholderText: "Путь к подписанному пакету или ID отката" }
            Row {
                spacing: Style.space(8)
                Repeater {
                    model: ["Установить пакет","Откатить"]
                    Chip {
                        required property int index
                        required property string modelData
                        width: (stack.width - Style.space(8))/2
                        enabled: !board.host.refreshing && (index === 0 ? kit.text.startsWith("/") : !!kit.text && !kit.text.startsWith("/"))
                        text: modelData
                        onClicked: board.host.execute(index === 0 ? "module-install" : "module-rollback",[packageId.currentText,kit.text.trim()])
                    }
                }
            }
            Label { width: stack.width; visible: !!board.info.transaction; text: "ID операции   " + (board.info.transaction || "") }
        }
        Label {
            visible: board.expanded && board.tab >= 4 && board.tab <= 6
            width: stack.width
            text: [ "Сервисные модули", "Активные потоки   /   принято и отправлено", "История   /   приём и отдача в байтах за секунду" ][board.tab-4] || ""
        }
        Label {
            visible: board.expanded && board.tab >= 4 && board.tab <= 6 && !(board.info.items || []).length
            text: board.host.refreshing ? "Запрашиваю данные…" : board.tab === 4 ? "Нет зарегистрированных модулей" : "Пока нет записей"
        }
        Repeater {
            model: board.expanded && board.tab >= 4 && board.tab <= 6 ? board.info.items || [] : []
            Column {
                id: row
                required property var modelData
                readonly property string moduleId: modelData.module_id || modelData.id || ""
                width: stack.width
                spacing: Style.space(6)
                Label {
                    width: stack.width
                    text: board.tab === 4 ? row.moduleId + "   ·   " + (row.modelData.observed || row.modelData.state || row.modelData.status || "—")
                        : board.tab === 5 ? row.modelData.target + " → " + row.modelData.upstream + "    ↓ " + (row.modelData.rx_bytes ?? "—") + "   ↑ " + (row.modelData.tx_bytes ?? "—")
                        : new Date(row.modelData.window_start_ms).toLocaleTimeString() + "    " + (row.modelData.node || "") + "    ↓ " + (row.modelData.rx_bps ?? "—") + "   ↑ " + (row.modelData.tx_bps ?? "—")
                }
                Row {
                    width: stack.width
                    spacing: Style.space(8)
                    visible: board.tab === 4 && (row.modelData.profiles || []).length > 0
                    C.ComboBox {
                        id: serviceProfile
                        width: (parent.width - parent.spacing)/2
                        model: row.modelData.profiles || []
                    }
                    Chip {
                        width: (parent.width - parent.spacing)/2
                        text: "Выбрать профиль"
                        enabled: !board.host.refreshing && !!serviceProfile.currentText
                        onClicked: board.host.execute("module-profile",[row.moduleId,serviceProfile.currentText])
                    }
                }
                Row {
                    width: stack.width
                    spacing: Style.space(8)
                    visible: board.tab === 4 && row.moduleId === "tg-ws-proxy"
                    C.TextField {
                        id: telegramPort
                        width: (parent.width - parent.spacing)/2
                        placeholderText: "Порт Telegram"
                        validator: IntValidator { bottom: 1; top: 65535 }
                    }
                    Chip {
                        width: (parent.width - parent.spacing)/2
                        text: "Применить порт"
                        enabled: !board.host.refreshing && telegramPort.acceptableInput
                        onClicked: board.host.execute("module-port",[row.moduleId,telegramPort.text])
                    }
                }
                Chip {
                    width: stack.width
                    visible: board.tab === 4 && !!row.modelData.autostart
                    enabled: !board.host.refreshing
                    text: row.modelData.autostart === "on" ? "Выключить автозапуск" : "Включить автозапуск"
                    onClicked: board.host.execute("module-autostart",[row.moduleId,row.modelData.autostart === "on" ? "off" : "on"])
                }
                Chip {
                    width: stack.width
                    visible: board.tab === 4 && typeof row.modelData.enabled === "boolean"
                    enabled: !!row.moduleId && !board.host.refreshing
                    text: row.modelData.enabled ? "Запретить запуск модуля" : "Разрешить запуск модуля"
                    onClicked: board.host.execute(row.modelData.enabled ? "disable" : "enable",[row.moduleId])
                }
                Row {
                    visible: board.tab === 4
                    spacing: Style.space(6)
                    Chip {
                        text: "Запустить"
                        width: (stack.width - Style.space(12))/3
                        enabled: !!row.moduleId && !board.host.refreshing
                        onClicked: board.host.execute("runtime-start",[row.moduleId])
                    }
                    Chip {
                        text: "Остановить"
                        width: (stack.width - Style.space(12))/3
                        enabled: !!row.moduleId && !board.host.refreshing
                        onClicked: board.host.execute("runtime-stop",[row.moduleId])
                    }
                    Chip {
                        text: "Перезапустить"
                        width: (stack.width - Style.space(12))/3
                        enabled: !!row.moduleId && !board.host.refreshing
                        onClicked: board.host.execute("runtime-restart",[row.moduleId])
                    }
                }
            }
        }
        Column {
            width: stack.width
            spacing: Style.space(10)
            visible: board.expanded && board.tab === 7
            Label {
                width: stack.width
                wrapMode: Text.Wrap
                elide: Text.ElideNone
                text: "1. Остановите сеанс. Вставьте ссылки серверов по одной на строку или адрес подписки.\n2. Укажите адрес проверки, доступный через ваш сервер.\n3. После импорта выберите узел на вкладке «Серверы» и запустите сеанс."
            }
            C.ComboBox { id: kind; width: stack.width; model: ["Ссылки серверов","Подписка HTTPS","Перенести подписку v4"] }
            C.ScrollView {
                width: stack.width
                visible: kind.currentIndex !== 2
                height: Style.space(86)
                C.TextArea {
                    id: source
                    placeholderText: "Вставьте ссылки здесь"
                    wrapMode: TextEdit.WrapAnywhere
                    textFormat: TextEdit.PlainText
                }
            }
            C.TextField { id: probe; width: stack.width; placeholderText: "HTTPS-адрес для проверки соединения" }
            C.CheckBox {
                id: remember
                visible: kind.currentIndex !== 0
                text: "Сохранить URL и обновлять раз в сутки"
                palette.windowText: board.ink
            }
            C.CheckBox {
                id: confirm
                text: "Заменить текущий каталог узлов"
                palette.windowText: board.ink
            }
            Chip {
                text: "Импортировать"
                width: stack.width
                filled: true
                enabled: !board.host.refreshing && board.dataView.state === "stopped" && confirm.checked && (kind.currentIndex === 2 || !!source.text.trim()) && probe.text.startsWith("https://")
                onClicked: {
                    board.host.execute("import",[["links","subscription","legacy"][kind.currentIndex],probe.text.trim(),remember.checked && kind.currentIndex !== 0 ? "remember" : "once"],kind.currentIndex === 2 ? "" : source.text.trim())
                    board.clearInput()
                }
            }
            Column {
                width: stack.width
                spacing: Style.space(6)
                visible: board.sub.saved === true
                Label {
                    width: stack.width
                    text: (board.sub.failed ? "Последняя попытка не удалась" : "Обновлено " + new Date(board.sub.updated * 1000).toLocaleString()) +
                        (board.sub.hours ? "   ·   " + board.sub.hours + " ч" : "   ·   вручную")
                }
                Row {
                    spacing: Style.space(6)
                    Repeater {
                        model: [0,6,12,24,48]
                        Chip {
                            required property int modelData
                            width: (stack.width - Style.space(24))/5
                            text: modelData ? modelData + " ч" : "Выкл."
                            filled: board.sub.hours === modelData
                            enabled: !board.host.refreshing
                            onClicked: board.host.execute("schedule",[String(modelData)])
                        }
                    }
                }
                Chip {
                    width: stack.width
                    enabled: !board.host.refreshing && board.dataView.state === "stopped"
                    text: "Обновить подписку сейчас"
                    onClicked: board.host.execute("refresh")
                }
                Chip {
                    width: stack.width
                    enabled: !board.host.refreshing
                    text: "Забыть URL, оставить серверы"
                    onClicked: board.host.execute("forget")
                }
            }
        }
    }
}
