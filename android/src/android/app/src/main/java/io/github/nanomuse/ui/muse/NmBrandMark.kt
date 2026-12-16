package io.github.nanomuse.ui.muse

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/**
 * The app's own mark, the Quanty Q — a violet-to-cyan squircle with a white ring and a
 * rounded tail — drawn from the same proportions as the web and launcher icons
 * (ai.quantrinity.in/icon.svg, 512 box). Used as the hero on sign-in and first-run pages.
 */
@Composable
fun NmBrandMark(size: Dp = 104.dp, modifier: Modifier = Modifier) {
    Canvas(modifier = modifier.size(size)) {
        val w = this.size.width
        val corner = CornerRadius(w * (112f / 512f), w * (112f / 512f))
        drawRoundRect(
            brush = Brush.linearGradient(
                colors = listOf(Color(0xFF8B6CFF), Color(0xFF22D3EE)),
                start = Offset.Zero,
                end = Offset(w, w),
            ),
            cornerRadius = corner,
        )
        drawCircle(
            color = Color.White,
            radius = w * (104f / 512f),
            center = Offset(w * (246f / 512f), w * (240f / 512f)),
            style = Stroke(width = w * (44f / 512f)),
        )
        drawLine(
            color = Color.White,
            start = Offset(w * (302f / 512f), w * (296f / 512f)),
            end = Offset(w * (372f / 512f), w * (366f / 512f)),
            strokeWidth = w * (48f / 512f),
            cap = StrokeCap.Round,
        )
    }
}
