import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import FishaoMarket 1.0

Rectangle {
    id: detail
    objectName: "detailPage"
    required property Market market
    // Qt boundary: QVariantMap of localized strings (Market.words), cached for teardown.
    property var cachedWords: ({})
    // Qt boundary: QVariantMap of localized strings (Market.words).
    readonly property var w: market ? market.words : cachedWords
    onMarketChanged: { if (market && market.words) cachedWords = market.words }
    Component.onCompleted: { if (market && market.words) cachedWords = market.words }
    // Qt boundary: QVariantMap of statistic values from Market.detailStats.
    readonly property var stats: market ? market.detailStats : ({})
    signal addPriceRequested(int fishId, int variant)
    signal removePriceRequested(int fishId, int variant)
    signal editExceptionRequested(int fishId)
    signal zoneGuideRequested(int fishId)
    readonly property History hist: market ? market.history : null
    readonly property bool loading: market ? market.historyLoading : false
    color: Theme.paper; radius: 12; border.color: Theme.line
    Accessible.name: w.detail_eyebrow

    Connections {
        target: detail.market
        function onLanguageChanged() { if (detail.market && detail.market.words) detail.cachedWords = detail.market.words }
    }
    function toneColor(tone) {
        return tone === "up" ? Theme.up : tone === "down" ? Theme.down : Theme.muted
    }

    component MetricCard: Rectangle {
        id: metric
        required property string title
        required property string value
        property color valueColor: Theme.ink
        implicitHeight: 62
        radius: 8
        color: Theme.surface
        border.color: Theme.line
        Accessible.name: metric.title + ": " + metric.value
        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: 11; anchors.rightMargin: 11
            anchors.topMargin: 8; anchors.bottomMargin: 8
            spacing: 2
            Label {
                Layout.fillWidth: true
                text: metric.title
                color: Theme.muted
                font.pixelSize: 10
                font.bold: true
                elide: Text.ElideRight
            }
            Label {
                Layout.fillWidth: true
                text: metric.value
                color: metric.valueColor
                font.pixelSize: 18
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 1; spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16; Layout.rightMargin: 16; Layout.topMargin: 13; Layout.bottomMargin: 8
            spacing: 10
            Image {
                objectName: "detailFishImage"
                Layout.preferredWidth: 120
                Layout.preferredHeight: 96
                Layout.alignment: Qt.AlignVCenter
                source: detail.market && detail.market.detailId >= 0
                        ? detail.market.fishImageSource(
                              detail.market.detailId, detail.market.assetRevision) : ""
                fillMode: Image.PreserveAspectFit
                smooth: true
                asynchronous: true
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 1
                        Label {
                            text: detail.w.detail_eyebrow; color: Theme.accent
                            font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.25
                        }
                        Label {
                            objectName: "detailFishTitle"
                            Layout.fillWidth: true
                            text: "#" + (detail.market ? detail.market.detailId : -1) + "  " + (detail.market ? detail.market.fishName : "")
                                + (detail.market && detail.market.otherName && detail.market.otherName !== detail.market.fishName
                                   ? "  /  " + detail.market.otherName : "")
                            color: Theme.ink; font.pixelSize: 21; font.weight: Font.DemiBold
                            elide: Text.ElideRight
                        }
                    }
                    ActionButton {
                        text: "×"; hint: detail.w.close || ""
                        font.pixelSize: 20; implicitWidth: 42; implicitHeight: 38
                        Accessible.name: detail.w.close
                        onClicked: if (detail.market) detail.market.closeDetail()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        VariantSwitch {
                            words: detail.w; variant: detail.market ? detail.market.detailVariant : 0
                            onChosen: value => { if (detail.market) detail.market.setDetailVariant(value) }
                        }
                        Rectangle {
                            objectName: "detailRarityChip"
                            implicitWidth: rarityRow.implicitWidth + 16
                            implicitHeight: 28
                            radius: 6; color: Theme.mint; border.color: Theme.line
                            Accessible.name: (detail.w.rarity || "") + " " + (detail.market ? detail.market.detailRating : 0) + " / 5"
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
                                    rating: detail.market ? detail.market.detailRating : 0
                                    starSize: 13
                                    visible: detail.market && detail.market.detailRating > 0
                                }
                                Label {
                                    visible: !detail.market || detail.market.detailRating === 0
                                    text: "—"; color: Theme.muted; font.pixelSize: 12
                                }
                            }
                        }
                        Rectangle {
                            objectName: "detailCategoryChip"
                            implicitWidth: categoryRow.implicitWidth + 16
                            implicitHeight: 28
                            radius: 6
                            color: detail.market && detail.market.detailFactor < 1 ? Theme.badgeAltBg : Theme.mint
                            border.color: Theme.line
                            Accessible.name: detail.market ? detail.market.detailRarityNote : ""
                            RowLayout {
                                id: categoryRow
                                anchors.centerIn: parent
                                spacing: 6
                                Label {
                                    objectName: "detailCategoryLabel"
                                    visible: detail.market && detail.market.detailFactor < 1
                                    text: detail.w.rarity_category; color: Theme.muted
                                    font.pixelSize: 11; font.bold: true
                                }
                                Label {
                                    objectName: "detailCategoryRarity"
                                    text: detail.market ? detail.market.detailRarityNote : ""
                                    color: detail.market && detail.market.detailFactor < 1 ? Theme.blue : Theme.muted
                                    font.pixelSize: 11; font.bold: true
                                }
                            }
                        }
                        Rectangle {
                            objectName: "detailBaitsChip"
                            implicitWidth: Math.min(baitRow.implicitWidth + 16, 300)
                            implicitHeight: 28
                            radius: 6; color: Theme.mint; border.color: Theme.line
                            Accessible.name: (detail.w.baits || "") + " " + (detail.market ? detail.market.detailBaits : "")
                            HoverHandler { id: baitsChipHover }
                            ToolTip.visible: baitsChipHover.hovered && detailBaitsLabel.truncated
                            ToolTip.delay: 250
                            ToolTip.text: detail.market ? detail.market.detailBaits : ""
                            RowLayout {
                                id: baitRow
                                anchors.centerIn: parent
                                spacing: 6
                                Label {
                                    text: detail.w.baits; color: Theme.muted
                                    font.pixelSize: 11; font.bold: true
                                }
                                Label {
                                    id: detailBaitsLabel
                                    objectName: "detailBaits"
                                    text: detail.market ? detail.market.detailBaits : ""
                                    color: Theme.ink
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                    Layout.maximumWidth: 230
                                }
                            }
                        }
                        Rectangle {
                            objectName: "detailSizeChip"
                            implicitWidth: Math.min(sizeRow.implicitWidth + 16, 200)
                            implicitHeight: 28
                            radius: 6; color: Theme.mint; border.color: Theme.line
                            Accessible.name: (detail.w.length || "") + " " + (detail.market ? detail.market.detailSize : "")
                            RowLayout {
                                id: sizeRow
                                anchors.centerIn: parent
                                spacing: 6
                                Label {
                                    text: detail.w.length; color: Theme.muted
                                    font.pixelSize: 11; font.bold: true
                                }
                                Label {
                                    objectName: "detailSize"
                                    text: detail.market ? detail.market.detailSize : ""
                                    color: Theme.ink
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                    Layout.maximumWidth: 150
                                }
                            }
                        }
                        Rectangle {
                            objectName: "detailLocationsChip"
                            implicitWidth: Math.min(locationsRow.implicitWidth + 16, 420)
                            implicitHeight: 28
                            radius: 6; color: Theme.mint; border.color: Theme.line
                            Accessible.name: (detail.w.locations || "") + " "
                                             + (detail.market ? detail.market.detailLocations : "")
                            HoverHandler { id: locChipHover }
                            ToolTip.visible: locChipHover.hovered && detailLocationsLabel.truncated
                            ToolTip.delay: 250
                            ToolTip.text: detail.market ? detail.market.detailLocations : ""
                            RowLayout {
                                id: locationsRow
                                anchors.centerIn: parent
                                spacing: 6
                                Label {
                                    text: detail.w.locations; color: Theme.muted
                                    font.pixelSize: 11; font.bold: true
                                }
                                Label {
                                    id: detailLocationsLabel
                                    objectName: "detailLocations"
                                    text: detail.market ? detail.market.detailLocations : ""
                                    color: Theme.ink
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                    Layout.maximumWidth: detail.market && detail.market.detailHasZones ? 290 : 320
                                }
                                AbstractButton {
                                    id: zoneHelpBtn
                                    objectName: "detailZoneGuideButton"
                                    visible: !!(detail.market && detail.market.detailHasZones)
                                    implicitWidth: 18
                                    implicitHeight: 18
                                    hoverEnabled: true
                                    Accessible.name: detail.w.zone_guide_button || "Mapa zón"
                                    ToolTip.visible: zoneHelpBtn.hovered
                                    ToolTip.delay: 200
                                    ToolTip.text: detail.w.zone_guide_title || "Nápověda k lokacím a zónám"
                                    onClicked: detail.zoneGuideRequested(detail.market.detailId)
                                    background: Rectangle {
                                        radius: 4
                                        color: zoneHelpBtn.hovered ? Theme.accent : Theme.paper
                                        border.color: Theme.accent
                                        border.width: 1
                                    }
                                    contentItem: Text {
                                        text: "?"
                                        color: zoneHelpBtn.hovered ? Theme.primaryText : Theme.accent
                                        font.pixelSize: 11
                                        font.bold: true
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                    }
                                }
                            }
                        }
                        Rectangle {
                            objectName: "detailCollectionsChip"
                            visible: !!(detail.market && detail.market.detailCollections.length > 0)
                            implicitWidth: Math.min(collectionsRow.implicitWidth + 16, 260)
                            implicitHeight: 28
                            radius: 6; color: Theme.mint; border.color: Theme.line
                            Accessible.name: (detail.w.collections || "") + " "
                                             + (detail.market ? detail.market.detailCollections : "")
                            HoverHandler { id: collectionsChipHover }
                            ToolTip.visible: collectionsChipHover.hovered && detailCollectionsLabel.truncated
                            ToolTip.delay: 250
                            ToolTip.text: detail.market ? detail.market.detailCollections : ""
                            RowLayout {
                                id: collectionsRow
                                anchors.centerIn: parent
                                spacing: 6
                                Label {
                                    text: detail.w.collections; color: Theme.muted
                                    font.pixelSize: 11; font.bold: true
                                }
                                Label {
                                    id: detailCollectionsLabel
                                    objectName: "detailCollections"
                                    text: detail.market ? detail.market.detailCollections : ""
                                    color: Theme.ink
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                    Layout.maximumWidth: 190
                                }
                            }
                        }
                        Item {
                            visible: !!(detail.market && detail.market.detailExceptionState.length > 0)
                            implicitWidth: detailExBadge.implicitWidth
                            implicitHeight: 28
                            StateBadge {
                                id: detailExBadge
                                objectName: "detailExceptionBadge"
                                anchors.verticalCenter: parent.verticalCenter
                                state: detail.market ? detail.market.detailExceptionState : ""
                                words: detail.w
                                HoverHandler { id: detailExHover }
                                ToolTip.visible: detailExHover.hovered && !!(detail.market && detail.market.detailExceptionSummary.length > 0)
                                ToolTip.delay: 250
                                ToolTip.text: detail.market ? detail.market.detailExceptionSummary : ""
                            }
                        }
                    }
                    Label {
                        Layout.alignment: Qt.AlignTop
                        Layout.topMargin: 6
                        text: detail.hist ? detail.hist.period : ""
                        color: Theme.muted; font.pixelSize: 12
                        elide: Text.ElideRight; horizontalAlignment: Text.AlignRight
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16; Layout.rightMargin: 16; Layout.bottomMargin: 8
            spacing: 8
            MetricCard {
                objectName: "detailStatToday"
                Layout.fillWidth: true
                title: detail.w.today
                value: detail.stats.todayText || ""
                valueColor: detail.toneColor(detail.stats.todayTone)
            }
            MetricCard {
                objectName: "detailStatChange"
                Layout.fillWidth: true
                title: detail.w.detail_change
                value: detail.stats.changeText || ""
                valueColor: detail.toneColor(detail.stats.changeTone)
            }
            MetricCard {
                objectName: "detailStatTypical"
                Layout.fillWidth: true
                title: detail.w.typical
                value: detail.stats.typicalText || ""
            }
            MetricCard {
                objectName: "detailStatDays"
                Layout.fillWidth: true
                title: detail.w.days_short
                value: String(detail.stats.days || 0)
            }
        }
        HistoryChart {
            objectName: "historyChart"
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.leftMargin: 8; Layout.rightMargin: 8; Layout.bottomMargin: 4
            history: detail.hist
            accessibleText: detail.w.chart_accessible || ""
            emptyText: detail.w.chart_empty || ""
            sparseText: detail.w.chart_sparse || ""
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.margins: 12; Layout.bottomMargin: 10
            spacing: 8
            ActionButton {
                objectName: "detailEditExceptionButton"
                Layout.alignment: Qt.AlignVCenter
                text: detail.market && detail.market.detailExceptionState.length > 0
                      ? (detail.w.detail_edit_exception || "Upravit výjimku")
                      : (detail.w.detail_add_exception || "Přidat výjimku")
                enabled: !!detail.market && detail.market.detailId >= 0 && !detail.market.busy
                onClicked: detail.editExceptionRequested(detail.market.detailId)
            }
            Label {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignVCenter
                text: (detail.w.chart_hint || "") + (detail.loading ? "  ·  " + (detail.w.history_loading || "") : "")
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            ActionButton {
                objectName: "removeManualPriceButton"
                Layout.alignment: Qt.AlignVCenter
                text: detail.w.manual_remove_button || ""
                enabled: !!detail.market && detail.market.detailId >= 0 && !detail.market.busy
                onClicked: detail.removePriceRequested(detail.market.detailId, detail.market.detailVariant)
            }
            ActionButton {
                objectName: "addManualPriceButton"
                Layout.alignment: Qt.AlignVCenter
                text: detail.w.manual_button || ""
                enabled: !!detail.market && detail.market.detailId >= 0 && !detail.market.busy
                onClicked: detail.addPriceRequested(detail.market.detailId, detail.market.detailVariant)
            }
        }
    }

    Rectangle {
        visible: detail.loading
        anchors.fill: parent; radius: 12; color: Theme.overlayBackdrop
        BusyIndicator { anchors.centerIn: parent; running: parent.visible }
    }
}
