pragma ComponentBehavior: Bound
import QtQuick

// Compact vector magnifying glass drawn on Canvas so it renders identically
// on Windows and Linux without depending on emoji font coverage.
Canvas {
    id: icon
    property color iconColor: Theme.muted
    property real strokeWidth: 1.7

    implicitWidth: 16
    implicitHeight: 16

    Component.onCompleted: requestPaint()
    onIconColorChanged: requestPaint()
    onStrokeWidthChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()

    Connections {
        target: Theme
        function onModeChanged() { icon.requestPaint() }
    }

    onPaint: {
        const ctx = getContext("2d")
        ctx.clearRect(0, 0, width, height)
        const w = width
        const h = height
        const s = Math.min(w, h)
        if (s <= 0)
            return

        const cx = w * 0.43
        const cy = h * 0.43
        const r = s * 0.27
        const offset = r * 0.7071

        ctx.strokeStyle = icon.iconColor
        ctx.lineWidth = icon.strokeWidth
        ctx.lineCap = "round"

        ctx.beginPath()
        ctx.arc(cx, cy, r, 0, Math.PI * 2)
        ctx.stroke()

        ctx.beginPath()
        ctx.moveTo(cx + offset, cy + offset)
        ctx.lineTo(w * 0.84, h * 0.84)
        ctx.stroke()
    }
}
