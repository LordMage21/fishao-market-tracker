import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: detail
    objectName: "detailPage"
    required property var market
    readonly property var w: market.words
    color: Theme.paper; radius: 12; border.color: Theme.line
    Accessible.name: w.detail_eyebrow

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 1; spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Layout.margins: 16; Layout.topMargin: 13; Layout.bottomMargin: 4
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; spacing: 1
                Label {
                    text: detail.w.detail_eyebrow; color: Theme.teal
                    font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.25
                }
                Label {
                    Layout.fillWidth: true
                    text: "#" + detail.market.detailId + "  " + detail.market.fishName
                        + (detail.market.otherName && detail.market.otherName !== detail.market.fishName
                           ? "  /  " + detail.market.otherName : "")
                    color: Theme.ink; font.pixelSize: 21; font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }
            }
            ActionButton {
                text: "×"; hint: detail.w.close
                font.pixelSize: 20; implicitWidth: 42; implicitHeight: 38
                Accessible.name: detail.w.close
                onClicked: detail.market.closeDetail()
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16; Layout.rightMargin: 16; Layout.bottomMargin: 8
            spacing: 8
            VariantSwitch {
                words: detail.w; variant: detail.market.detailVariant
                onChosen: value => detail.market.setDetailVariant(value)
            }
            Rectangle {
                objectName: "detailRarityChip"
                Layout.alignment: Qt.AlignVCenter
                implicitWidth: rarityRow.implicitWidth + 16
                implicitHeight: 28
                radius: 6; color: Theme.mint; border.color: Theme.line
                Accessible.name: detail.w.rarity + " " + detail.market.detailRating + " / 5"
                RowLayout {
                    id: rarityRow
                    anchors.centerIn: parent
                    spacing: 6
                    Label {
                        text: detail.w.rarity; color: Theme.muted
                        font.pixelSize: 11; font.bold: true
                    }
                    RarityStars {
                        objectName: "detailRarity"
                        rating: detail.market.detailRating
                        starSize: 13
                        visible: detail.market.detailRating > 0
                    }
                    Label {
                        visible: detail.market.detailRating === 0
                        text: "—"; color: Theme.muted; font.pixelSize: 12
                    }
                }
            }
            Label {
                Layout.fillWidth: true
                text: detail.market.history.period
                color: Theme.muted; font.pixelSize: 12
                elide: Text.ElideRight; horizontalAlignment: Text.AlignRight
            }
        }
        HistoryChart {
            objectName: "historyChart"
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.leftMargin: 8; Layout.rightMargin: 8; Layout.bottomMargin: 4
            history: detail.market.history
            emptyText: detail.w.chart_empty
            sparseText: detail.w.chart_sparse
        }
        Label {
            Layout.fillWidth: true
            Layout.margins: 12; Layout.bottomMargin: 10
            text: detail.w.chart_hint + (detail.market.historyLoading ? "  ·  " + detail.w.history_loading : "")
            color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
        }
    }

    Rectangle {
        visible: detail.market.historyLoading
        anchors.fill: parent; radius: 12; color: "#d9ffffff"
        BusyIndicator { anchors.centerIn: parent; running: parent.visible }
    }
}
