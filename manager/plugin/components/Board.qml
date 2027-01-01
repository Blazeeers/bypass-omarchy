pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as C
import qs.Commons

Flickable {
    id: board
    required property var host
    property bool expanded: false
    property int tab: 0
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
                    text: board.host.stale ? "Проверьте запуск ядра" : board.host.level === "degraded"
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
                enabled: !board.host.refreshing && (board.live || board.dataView.state === "stopped")
                text: board.live ? "Остановить" : "Запустить"
                onClicked: board.host.request(board.live ? "stop" : "start")
            }
            Chip {
                width: (parent.width - parent.spacing) / 2
                text: board.expanded ? "Обновить" : "Управление  ↗"
                onClicked: board.expanded ? board.host.request("details") : board.expand()
            }
        }
        Row {
            visible: board.expanded
            width: parent.width
            spacing: Style.space(6)
            Repeater {
                model: ["Система", "Профили", "Серверы"]
                Chip {
                    required property int index
                    required property string modelData
                    width: (stack.width - Style.space(12)) / 3
                    text: modelData
                    filled: board.tab === index
                    onClicked: board.tab = index
                }
            }
        }
        Repeater {
            model: !board.expanded ? [] : board.tab === 0 ?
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
            visible: board.expanded && board.tab !== 0 && !(board.listing.items || []).length
            text: board.listing.error || (board.listing.items ? "Список пуст" : "Нет данных")
        }
    }
}
