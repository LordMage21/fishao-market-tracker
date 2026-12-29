import QtQuick
import QtQuick.Controls
import FishaoMarket 1.0

Item {
    id: chart
    required property History history
    readonly property History hist: history
    Accessible.role: Accessible.Graphic
    Accessible.name: chart.accessibleText
    property string accessibleText: ""
    property string emptyText: ""
    property string sparseText: ""
    property int dayWidth: 68
    readonly property int axisLeft: 52
    readonly property int gutterRight: 190
    readonly property int plotTop: 18
    readonly property int plotBottom: height - 46
    readonly property real plotWidth: Math.max(1, (chart.hist ? chart.hist.totalDays : 0) * chart.dayWidth)
    readonly property real contentWidth: Math.max(chart.plotWidth, scroller.width)
    // Qt boundary: QVariantMap returned by History.frame(); empty until refresh().
    property var frame: ({})
    // Qt boundary: QVariantMap returned by History.pick()/band_hover(), or an empty object.
    property var hover: ({})
    // Last stable scroll position seen with real data. Tracked separately
    // because the controller reloads via an empty intermediate history, which
    // would clamp contentX to 0 before the real data arrives.
    property real lastScrollX: 0
    property bool lastScrollAtEnd: false
    property real pendingRestoreX: -1
    property bool pendingAtEnd: false

    onHoverChanged: { surface.requestPaint(); gutter.requestPaint() }
    onFrameChanged: { surface.requestPaint(); yAxis.requestPaint(); gutter.requestPaint() }
    onHeightChanged: { surface.requestPaint(); yAxis.requestPaint(); gutter.requestPaint() }
    onWidthChanged: { surface.requestPaint(); yAxis.requestPaint(); gutter.requestPaint() }
    onDayWidthChanged: refresh()

    function refresh(keepPosition) {
        if (!history) { frame = ({}); return }
        if (keepPosition && pendingRestoreX < 0) {
            pendingRestoreX = lastScrollX
            pendingAtEnd = lastScrollAtEnd
        }
        frame = history.frame(plotWidth)
        hover = {}
        Qt.callLater(function() {
            if (keepPosition) {
                // An empty intermediate frame during reload has no data yet:
                // keep the pending position until the real frame arrives. If a
                // queued callback already restored it, there is nothing to do.
                if (pendingRestoreX >= 0 && chart.hist && chart.hist.pointCount > 0) {
                    if (pendingAtEnd)
                        chart.scrollToEnd()
                    else
                        scroller.contentX = Math.min(pendingRestoreX,
                                                     Math.max(0, chart.contentWidth - scroller.width))
                    chart.pendingRestoreX = -1
                    chart.pendingAtEnd = false
                }
            } else {
                chart.pendingRestoreX = -1
                chart.pendingAtEnd = false
                chart.scrollToEnd()
            }
        })
    }
    function scrollToEnd() {
        scroller.contentX = Math.max(0, scroller.contentWidth - scroller.width)
    }
    function px(fraction) { return fraction * plotWidth - scroller.contentX }
    function py(value) {
        if (!frame.high && frame.high !== 0) return plotBottom
        return plotBottom - (value - frame.low) / Math.max(1e-9, frame.high - frame.low) * (plotBottom - plotTop)
    }
    function levelColor(key) {
        return key === "min" ? Theme.chartMin : key === "max" ? Theme.chartMax
             : key === "typical" ? Theme.muted : key === "custom" ? Theme.blue : Theme.violet
    }
    // Qt Canvas does not implement ctx.roundRect, so build the path manually.
    function roundedPath(ctx, x, y, w, h, r) {
        ctx.beginPath()
        ctx.moveTo(x + r, y)
        ctx.lineTo(x + w - r, y)
        ctx.quadraticCurveTo(x + w, y, x + w, y + r)
        ctx.lineTo(x + w, y + h - r)
        ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h)
        ctx.lineTo(x + r, y + h)
        ctx.quadraticCurveTo(x, y + h, x, y + h - r)
        ctx.lineTo(x, y + r)
        ctx.quadraticCurveTo(x, y, x + r, y)
        ctx.closePath()
    }

    Component.onCompleted: refresh()
    Connections {
        target: Theme
        function onModeChanged() {
            surface.requestPaint()
            yAxis.requestPaint()
            gutter.requestPaint()
        }
    }
    Connections {
        target: chart.hist
        function onChanged() { chart.refresh(chart.hist ? chart.hist.preserveScroll : false) }
    }
    Connections {
        target: scroller
        function onContentXChanged() {
            chart.hover = {}
            surface.requestPaint()
            // Remember the stable position only while real data is shown; the
            // empty intermediate reload would otherwise overwrite it with 0.
            if (chart.hist && chart.hist.pointCount > 0 && chart.pendingRestoreX < 0) {
                chart.lastScrollX = scroller.contentX
                chart.lastScrollAtEnd = scroller.atXEnd
            }
        }
    }

    // Fixed Y axis; only the plot scrolls horizontally.
    Canvas {
        id: yAxis
        width: chart.axisLeft
        height: chart.height
        anchors.left: parent.left
        anchors.top: parent.top
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const f = chart.frame
            if (!f.yTicks) return
            const T = chart.plotTop, B = chart.plotBottom
            ctx.font = "11px sans-serif"
            ctx.fillStyle = Theme.muted
            ctx.textAlign = "right"
            ctx.textBaseline = "middle"
            for (const value of f.yTicks) ctx.fillText(String(value), width - 8, chart.py(value))
            ctx.strokeStyle = Theme.chartAxis
            ctx.beginPath(); ctx.moveTo(width - 1, T); ctx.lineTo(width - 1, B); ctx.stroke()
            ctx.textAlign = "right"; ctx.fillText("FB", width - 8, T - 10)
        }
    }

    Flickable {
        id: scroller
        objectName: "historyScroller"
        z: 1
        anchors.left: parent.left
        anchors.leftMargin: chart.axisLeft
        anchors.right: parent.right
        anchors.rightMargin: chart.gutterRight
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        contentWidth: chart.contentWidth
        contentHeight: height
        flickableDirection: Flickable.HorizontalFlick
        boundsBehavior: Flickable.StopAtBounds
        clip: true
        ScrollBar.horizontal: ScrollBar {
            objectName: "historyScrollBar"
            policy: chart.contentWidth > scroller.width ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
        }
        WheelHandler {
            onWheel: event => {
                const delta = event.angleDelta.y !== 0 ? event.angleDelta.y : event.angleDelta.x
                if (delta === 0) return
                scroller.contentX = Math.max(0, Math.min(scroller.contentWidth - scroller.width,
                                                         scroller.contentX - delta))
            }
        }
        Item { width: chart.contentWidth; height: scroller.height }
    }

    // The canvas is fixed to the viewport; it redraws only the visible slice.
    Canvas {
        id: surface
        z: 0
        anchors.fill: scroller
        onWidthChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const f = chart.frame
            if (!f.runs) return
            const L = 0, R = width, T = chart.plotTop, B = chart.plotBottom
            // Y grid; the labels live in the fixed left axis.
            ctx.strokeStyle = Theme.chartGrid; ctx.lineWidth = 1
            for (const value of f.yTicks) {
                const y = chart.py(value)
                ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke()
            }
            // One grid line and one short date label for every visible day.
            ctx.font = "10px sans-serif"
            ctx.textAlign = "center"; ctx.textBaseline = "top"
            ctx.fillStyle = Theme.muted
            for (const tick of f.xTicks) {
                const x = chart.px(tick[0])
                if (x < -40 || x > width + 40) continue
                ctx.strokeStyle = Theme.chartGridMinor
                ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, B); ctx.stroke()
                ctx.textAlign = x < 18 ? "left" : x > width - 18 ? "right" : "center"
                ctx.fillText(tick[1], x, B + 8)
            }
            ctx.textAlign = "center"
            // X axis baseline.
            ctx.strokeStyle = Theme.chartAxis
            ctx.beginPath(); ctx.moveTo(L, B); ctx.lineTo(R, B); ctx.stroke()
            // Draw an estimate band whole, or split at splitX (left: pre-exception, right: active).
            function drawBand(after, before, splitX, color) {
                if (!after || after.length !== 2) return
                ctx.fillStyle = color
                if (before && before.length === 2 && splitX > 0 && splitX < 1) {
                    const sx = Math.max(L, Math.min(R, chart.px(splitX)))
                    const by1 = chart.py(before[1]), by0 = chart.py(before[0])
                    if (sx > L)
                        ctx.fillRect(L, by1, sx - L, Math.max(2, by0 - by1))
                    const ay1 = chart.py(after[1]), ay0 = chart.py(after[0])
                    if (sx < R)
                        ctx.fillRect(sx, ay1, R - sx, Math.max(2, ay0 - ay1))
                } else {
                    const y1 = chart.py(after[1]), y0 = chart.py(after[0])
                    ctx.fillRect(L, y1, R - L, Math.max(2, y0 - y1))
                }
            }
            // Default estimate band: fill only, no outline.
            drawBand(f.band, f.bandBefore, f.bandSplitX, Theme.chartBand)
            // Custom estimate band: fill only, translucent enough for overlaps.
            drawBand(f.customBand, f.customBandBefore, f.customBandSplitX, Theme.chartBandCustom)
            // min/max/median/estimate reference lines.
            for (const level of f.levels) {
                ctx.strokeStyle = chart.levelColor(level[1]); ctx.setLineDash([5, 4])
                ctx.beginPath(); ctx.moveTo(L, chart.py(level[0])); ctx.lineTo(R, chart.py(level[0])); ctx.stroke()
                ctx.setLineDash([])
            }
            // Exception effective-date marker and global stats-start marker.
            // Both can be visible when the global stats start is later than the exception date.
            let exShown = NaN
            if (f.exceptionLine && f.exceptionLine.x !== undefined) {
                const ex = chart.px(f.exceptionLine.x)
                if (ex >= L && ex <= R) {
                    exShown = ex
                    ctx.strokeStyle = Theme.chartException; ctx.lineWidth = 1.5; ctx.setLineDash([5, 4])
                    ctx.beginPath(); ctx.moveTo(ex, T); ctx.lineTo(ex, B); ctx.stroke()
                    ctx.setLineDash([])
                    ctx.fillStyle = Theme.chartException
                    ctx.font = "bold 10px sans-serif"
                    ctx.textAlign = ex > width - 110 ? "right" : "left"
                    ctx.textBaseline = "top"
                    ctx.fillText(f.exceptionLine.label, ex + (ctx.textAlign === "right" ? -5 : 5), T + 2)
                }
            }
            if (f.statsLine && f.statsLine.x !== undefined) {
                const sx = chart.px(f.statsLine.x)
                if (sx >= L && sx <= R) {
                    ctx.strokeStyle = Theme.gold; ctx.lineWidth = 1.5; ctx.setLineDash([5, 4])
                    ctx.beginPath(); ctx.moveTo(sx, T); ctx.lineTo(sx, B); ctx.stroke()
                    ctx.setLineDash([])
                    ctx.fillStyle = Theme.gold
                    ctx.font = "bold 10px sans-serif"
                    ctx.textAlign = sx > width - 110 ? "right" : "left"
                    ctx.textBaseline = "top"
                    const labelY = !isNaN(exShown) && Math.abs(sx - exShown) < 130 ? T + 15 : T + 2
                    ctx.fillText(f.statsLine.label, sx + (ctx.textAlign === "right" ? -5 : 5), labelY)
                }
            }
            // Price runs; clip to the viewport so off-screen parts do not matter.
            ctx.save()
            ctx.beginPath(); ctx.rect(L, T, R - L, B - T); ctx.clip()
            ctx.strokeStyle = Theme.accent; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.lineCap = "round"
            for (const run of f.runs) {
                ctx.beginPath()
                for (let i = 0; i < run.length; i++) {
                    const x = chart.px(run[i][0])
                    const y = chart.py(run[i][1])
                    if (i === 0) ctx.moveTo(x, y)
                    else ctx.lineTo(x, y)
                }
                ctx.stroke()
            }
            // Markers when there is enough horizontal space per day.
            if (f.markers) {
                ctx.fillStyle = Theme.accent
                for (const run of f.runs) for (const point of run) {
                    const x = chart.px(point[0])
                    if (x < 0 || x > width) continue
                    ctx.beginPath(); ctx.arc(x, chart.py(point[1]), 3, 0, Math.PI * 2); ctx.fill()
                }
            }
            ctx.restore()
            // Hover crosshair, price line and tooltip, clamped to the visible viewport.
            const h = chart.hover
            if (h.price !== undefined) {
                const x = chart.px(h.x), y = chart.py(h.price)
                const bandHover = h.band !== undefined
                const lineColor = h.band === "custom" ? Theme.blue
                                : h.band === "estimate" ? Theme.violet : Theme.accent
                ctx.strokeStyle = lineColor; ctx.lineWidth = 1; ctx.setLineDash([5, 4])
                ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke()
                ctx.setLineDash([])
                if (!bandHover) {
                    ctx.strokeStyle = Theme.chartDashed; ctx.setLineDash([2, 3])
                    ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, B); ctx.stroke()
                    ctx.setLineDash([])
                    ctx.fillStyle = Theme.accent; ctx.strokeStyle = Theme.paper; ctx.lineWidth = 2
                    ctx.beginPath(); ctx.arc(x, y, 5, 0, Math.PI * 2); ctx.fill(); ctx.stroke()
                }
                const title = h.label, sub = h.source || ""
                ctx.font = "bold 12px sans-serif"
                const tw = Math.max(ctx.measureText(title).width, ctx.measureText(sub).width) + 20
                ctx.font = "11px sans-serif"
                const th = sub ? 44 : 30
                let tx = Math.max(2, Math.min(width - tw - 2, x + 12))
                let ty = Math.min(B - th - 2, Math.max(T + 2, y - th - 10))
                ctx.fillStyle = Theme.chartPopupBg; ctx.strokeStyle = Theme.chartPopupBorder
                chart.roundedPath(ctx, tx, ty, tw, th, 6); ctx.fill(); ctx.stroke()
                ctx.fillStyle = Theme.ink; ctx.textAlign = "left"; ctx.textBaseline = "top"
                ctx.font = "bold 12px sans-serif"; ctx.fillText(title, tx + 10, ty + 8)
                if (sub) {
                    ctx.font = "11px sans-serif"; ctx.fillStyle = Theme.muted
                    ctx.fillText(sub, tx + 10, ty + 26)
                }
            }
        }
    }

    MouseArea {
        z: 2
        anchors.fill: scroller
        anchors.bottomMargin: 32
        hoverEnabled: true
        acceptedButtons: Qt.NoButton
        onPositionChanged: mouse => {
            const f = chart.frame
            if (!f.runs) {
                chart.hover = {}
                surface.requestPaint()
                return
            }
            const plotHeight = Math.max(1, chart.plotBottom - chart.plotTop)
            const value = f.high - (mouse.y - chart.plotTop) / plotHeight * (f.high - f.low)
            const tolerance = 6 / plotHeight * (f.high - f.low)
            const fx = (mouse.x + scroller.contentX) / chart.plotWidth
            chart.hover = {}
            if (!chart.history) return
            const band = chart.history.band_hover(value, tolerance, fx)
            if (band && Object.keys(band).length) {
                band.x = fx
                chart.hover = band
            } else {
                chart.hover = chart.history.pick(fx, 14 / chart.plotWidth)
            }
            surface.requestPaint()
        }
        onExited: {
            chart.hover = {}
            surface.requestPaint()
        }
    }

    // Fixed right gutter with the level labels and the hover value.
    Canvas {
        id: gutter
        z: 2
        width: chart.gutterRight
        height: chart.height
        anchors.right: parent.right
        anchors.top: parent.top
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const f = chart.frame
            if (!f.levels) return
            const T = chart.plotTop, B = chart.plotBottom
            ctx.strokeStyle = Theme.chartAxis
            ctx.beginPath(); ctx.moveTo(0, T); ctx.lineTo(0, B); ctx.stroke()
            const items = f.levels.map(l => ({ value: l[0], y: chart.py(l[0]), key: l[1], label: l[2] }))
            items.sort((a, b) => a.y - b.y)
            const gap = 16
            for (let i = 1; i < items.length; i++) items[i].y = Math.max(items[i].y, items[i - 1].y + gap)
            if (items.length) {
                items[items.length - 1].y = Math.min(items[items.length - 1].y, B - 6)
                for (let i = items.length - 2; i >= 0; i--) items[i].y = Math.min(items[i].y, items[i + 1].y - gap)
            }
            ctx.textAlign = "left"; ctx.textBaseline = "middle"
            for (const item of items) {
                const color = chart.levelColor(item.key)
                ctx.strokeStyle = color
                ctx.beginPath(); ctx.moveTo(0, chart.py(item.value)); ctx.lineTo(8, item.y); ctx.stroke()
                ctx.fillStyle = color; ctx.font = "bold 11px sans-serif"
                ctx.fillText(item.label, 12, item.y)
                ctx.font = "11px sans-serif"
            }
            const h = chart.hover
            if (h.price !== undefined) {
                const y = chart.py(h.price)
                ctx.font = "bold 11px sans-serif"
                const value = h.value || ""
                const vw = Math.max(42, ctx.measureText(value).width + 14)
                const vh = 20
                const vx = 8
                const vy = Math.min(B - vh, Math.max(T, y - vh / 2))
                const tagColor = h.band === "custom" ? Theme.blue
                               : h.band === "estimate" ? Theme.violet : Theme.accent
                ctx.fillStyle = Theme.chartPopupBg; ctx.strokeStyle = tagColor
                chart.roundedPath(ctx, vx, vy, vw, vh, 4); ctx.fill(); ctx.stroke()
                ctx.fillStyle = tagColor; ctx.textAlign = "left"; ctx.textBaseline = "middle"
                ctx.fillText(value, vx + 7, vy + vh / 2)
            }
        }
    }

    Label {
        anchors.centerIn: parent
        visible: !chart.hist || chart.hist.pointCount === 0
        text: chart.emptyText
        color: Theme.muted
        font.pixelSize: 13
        font.bold: true
    }
    Label {
        anchors.left: parent.left
        anchors.top: parent.top
        anchors.leftMargin: chart.axisLeft + 10
        anchors.topMargin: chart.plotTop + 8
        visible: chart.hist && chart.hist.pointCount > 0 && chart.hist.pointCount < 3
        text: chart.sparseText
        color: Theme.muted
        font.pixelSize: 11
    }
}
