// Generated from the lucide-react 1.85.0 icon data, the icon set the Kinora web app uses.
// Lucide is ISC licensed, Copyright (c) Lucide Icons and Contributors.
package com.kinora.tv.ui.icons

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.addPathNodes
import androidx.compose.ui.unit.dp

/** Lucide icons drawn with round two pixel strokes on a 24 pixel grid, tinted by the Icon that shows them. */
object LucideIcons {
    val User: ImageVector by lazy {
        lucide(
            "user",
            "M 19 21 v -2 a 4 4 0 0 0 -4 -4 H 9 a 4 4 0 0 0 -4 4 v 2",
            "M 8 7 a 4 4 0 1 0 8 0 a 4 4 0 1 0 -8 0 Z",
        )
    }

    val Smile: ImageVector by lazy {
        lucide(
            "smile",
            "M 15 10 V 9",
            "M 16.472 15 a 6 6 0 0 1 -8.943 0",
            "M 9 10 V 9",
            "M 2 12 a 10 10 0 1 0 20 0 a 10 10 0 1 0 -20 0 Z",
        )
    }

    val Star: ImageVector by lazy { lucide("star", STAR_PATH) }

    /** The star filled in, for a chosen rating. */
    val StarFilled: ImageVector by lazy { lucide("star-filled", STAR_PATH, filled = true) }

    val Heart: ImageVector by lazy { lucide("heart", HEART_PATH) }

    /** The heart filled in, for a liked song or album. */
    val HeartFilled: ImageVector by lazy { lucide("heart-filled", HEART_PATH, filled = true) }

    val Cat: ImageVector by lazy {
        lucide(
            "cat",
            "M 12 5 c .67 0 1.35 .09 2 .26 1.78 -2 5.03 -2.84 6.42 -2.26 1.4 .58 -.42 7 -.42 7 .57 1.07 1 2.24 1 3.44 C 21 17.9 16.97 21 12 21 s -9 -3 -9 -7.56 c 0 -1.25 .5 -2.4 1 -3.44 0 0 -1.89 -6.42 -.5 -7 1.39 -.58 4.72 .23 6.5 2.23 A 9.04 9.04 0 0 1 12 5 Z",
            "M 8 14 v .5",
            "M 16 14 v .5",
            "M 11.25 16.25 h 1.5 L 12 17 l -.75 -.75 Z",
        )
    }

    val Dog: ImageVector by lazy {
        lucide(
            "dog",
            "M 11.25 16.25 h 1.5 L 12 17 z",
            "M 16 14 v .5",
            "M 4.42 11.247 A 13.152 13.152 0 0 0 4 14.556 C 4 18.728 7.582 21 12 21 s 8 -2.272 8 -6.444 a 11.702 11.702 0 0 0 -.493 -3.309",
            "M 8 14 v .5",
            "M 8.5 8.5 c -.384 1.05 -1.083 2.028 -2.344 2.5 -1.931 .722 -3.576 -.297 -3.656 -1 -.113 -.994 1.177 -6.53 4 -7 1.923 -.321 3.651 .845 3.651 2.235 A 7.497 7.497 0 0 1 14 5.277 c 0 -1.39 1.844 -2.598 3.767 -2.277 2.823 .47 4.113 6.006 4 7 -.08 .703 -1.725 1.722 -3.656 1 -1.261 -.472 -1.855 -1.45 -2.239 -2.5",
        )
    }

    val Rabbit: ImageVector by lazy {
        lucide(
            "rabbit",
            "M 13 16 a 3 3 0 0 1 2.24 5",
            "M 18 12 h .01",
            "M 18 21 h -8 a 4 4 0 0 1 -4 -4 7 7 0 0 1 7 -7 h .2 L 9.6 6.4 a 1 1 0 1 1 2.8 -2.8 L 15.8 7 h .2 c 3.3 0 6 2.7 6 6 v 1 a 2 2 0 0 1 -2 2 h -1 a 3 3 0 0 0 -3 3",
            "M 20 8.54 V 4 a 2 2 0 1 0 -4 0 v 3",
            "M 7.612 12.524 a 3 3 0 1 0 -1.6 4.3",
        )
    }

    val Bird: ImageVector by lazy {
        lucide(
            "bird",
            "M 16 7 h .01",
            "M 3.4 18 H 12 a 8 8 0 0 0 8 -8 V 7 a 4 4 0 0 0 -7.28 -2.3 L 2 20",
            "m 20 7 2 .5 -2 .5",
            "M 10 18 v 3",
            "M 14 17.75 V 21",
            "M 7 18 a 6 6 0 0 0 3.84 -10.61",
        )
    }

    val Fish: ImageVector by lazy {
        lucide(
            "fish",
            "M 6.5 12 c .94 -3.46 4.94 -6 8.5 -6 3.56 0 6.06 2.54 7 6 -.94 3.47 -3.44 6 -7 6 s -7.56 -2.53 -8.5 -6 Z",
            "M 18 12 v .5",
            "M 16 17.93 a 9.77 9.77 0 0 1 0 -11.86",
            "M 7 10.67 C 7 8 5.58 5.97 2.73 5.5 c -1 1.5 -1 5 .23 6.5 -1.24 1.5 -1.24 5 -.23 6.5 C 5.58 18.03 7 16 7 13.33",
            "M 10.46 7.26 C 10.2 5.88 9.17 4.24 8 3 h 5.8 a 2 2 0 0 1 1.98 1.67 l .23 1.4",
            "m 16.01 17.93 -.23 1.4 A 2 2 0 0 1 13.8 21 H 9.5 a 5.96 5.96 0 0 0 1.49 -3.98",
        )
    }

    val Rocket: ImageVector by lazy {
        lucide(
            "rocket",
            "M 12 15 v 5 s 3.03 -.55 4 -2 c 1.08 -1.62 0 -5 0 -5",
            "M 4.5 16.5 c -1.5 1.26 -2 5 -2 5 s 3.74 -.5 5 -2 c .71 -.84 .7 -2.13 -.09 -2.91 a 2.18 2.18 0 0 0 -2.91 -.09",
            "M 9 12 a 22 22 0 0 1 2 -3.95 A 12.88 12.88 0 0 1 22 2 c 0 2.72 -.78 7.5 -6 11 a 22.4 22.4 0 0 1 -4 2 z",
            "M 9 12 H 4 s .55 -3.03 2 -4 c 1.62 -1.08 5 .05 5 .05",
        )
    }

    val Ghost: ImageVector by lazy {
        lucide(
            "ghost",
            "M 15 10 v 1",
            "M 7.528 20.472 a 1.6 1.6 0 0 1 2.277 0 l 1.057 1.056 a 1.6 1.6 0 0 0 2.276 0 l 1.057 -1.056 a 1.6 1.6 0 0 1 2.277 0 l 1.114 1.114 a 1.4 1.4 0 0 0 2.414 -1 V 10 a 8 8 0 0 0 -16 0 v 10.586 a 1.4 1.4 0 0 0 2.414 1 z",
            "M 9 10 v 1",
        )
    }

    val Crown: ImageVector by lazy {
        lucide(
            "crown",
            "M 11.562 3.266 a .5 .5 0 0 1 .876 0 L 15.39 8.87 a 1 1 0 0 0 1.516 .294 L 21.183 5.5 a .5 .5 0 0 1 .798 .519 l -2.834 10.246 a 1 1 0 0 1 -.956 .734 H 5.81 a 1 1 0 0 1 -.957 -.734 L 2.02 6.02 a .5 .5 0 0 1 .798 -.519 l 4.276 3.664 a 1 1 0 0 0 1.516 -.294 z",
            "M 5 21 h 14",
        )
    }

    val Gamepad2: ImageVector by lazy {
        lucide(
            "gamepad-2",
            "M 6 11 L 10 11",
            "M 8 9 L 8 13",
            "M 15 12 L 15.01 12",
            "M 18 10 L 18.01 10",
            "M 17.32 5 H 6.68 a 4 4 0 0 0 -3.978 3.59 c -.006 .052 -.01 .101 -.017 .152 C 2.604 9.416 2 14.456 2 16 a 3 3 0 0 0 3 3 c 1 0 1.5 -.5 2 -1 l 1.414 -1.414 A 2 2 0 0 1 9.828 16 h 4.344 a 2 2 0 0 1 1.414 .586 L 17 18 c .5 .5 1 1 2 1 a 3 3 0 0 0 3 -3 c 0 -1.545 -.604 -6.584 -.685 -7.258 -.007 -.05 -.011 -.1 -.017 -.151 A 4 4 0 0 0 17.32 5 z",
        )
    }

    val Music: ImageVector by lazy {
        lucide(
            "music",
            "M 21 16 V 3 a 1 1 0 0 0 -1.28 -.96 l -10 2.917 a 1 1 0 0 0 -.72 .96 V 19",
            "M 15 16 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 3 19 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
        )
    }

    val Sun: ImageVector by lazy {
        lucide(
            "sun",
            "M 8 12 a 4 4 0 1 0 8 0 a 4 4 0 1 0 -8 0 Z",
            "M 12 2 v 2",
            "M 12 20 v 2",
            "m 4.93 4.93 1.41 1.41",
            "m 17.66 17.66 1.41 1.41",
            "M 2 12 h 2",
            "M 20 12 h 2",
            "m 6.34 17.66 -1.41 1.41",
            "m 19.07 4.93 -1.41 1.41",
        )
    }

    val Moon: ImageVector by lazy {
        lucide(
            "moon",
            "M 20.985 12.486 a 9 9 0 1 1 -9.473 -9.472 c .405 -.022 .617 .46 .402 .803 a 6 6 0 0 0 8.268 8.268 c .344 -.215 .825 -.004 .803 .401",
        )
    }

    val Flower: ImageVector by lazy {
        lucide(
            "flower",
            "M 9 12 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 12 16.5 A 4.5 4.5 0 1 1 7.5 12 4.5 4.5 0 1 1 12 7.5 a 4.5 4.5 0 1 1 4.5 4.5 4.5 4.5 0 1 1 -4.5 4.5",
            "M 12 7.5 V 9",
            "M 7.5 12 H 9",
            "M 16.5 12 H 15",
            "M 12 16.5 V 15",
            "m 8 8 1.88 1.88",
            "M 14.12 9.88 16 8",
            "m 8 16 1.88 -1.88",
            "M 14.12 14.12 16 16",
        )
    }

    val Zap: ImageVector by lazy {
        lucide(
            "zap",
            "M 15.914 4 a 1.5 1.5 0 0 0 -2.474 -1.561 l -9 9 A 1.5 1.5 0 0 0 5.5 14 h 4.002 a .5 .5 0 0 1 .471 .666 L 8.086 20 a 1.5 1.5 0 0 0 2.475 1.56 l 9 -9 A 1.5 1.5 0 0 0 18.5 10 h -3.997 a .5 .5 0 0 1 -.472 -.667 z",
        )
    }

    val Lock: ImageVector by lazy {
        lucide(
            "lock",
            "M 5 11 h 14 a 2 2 0 0 1 2 2 v 7 a 2 2 0 0 1 -2 2 h -14 a 2 2 0 0 1 -2 -2 v -7 a 2 2 0 0 1 2 -2 Z",
            "M 7 11 V 7 a 5 5 0 0 1 10 0 v 4",
        )
    }

    val Play: ImageVector by lazy {
        lucide(
            "play",
            "M 5 5 a 2 2 0 0 1 3.008 -1.728 l 11.997 6.998 a 2 2 0 0 1 .003 3.458 l -12 7 A 2 2 0 0 1 5 19 z",
        )
    }

    val RotateCcw: ImageVector by lazy {
        lucide(
            "rotate-ccw",
            "M 3 12 a 9 9 0 1 0 9 -9 9.75 9.75 0 0 0 -6.74 2.74 L 3 8",
            "M 3 3 v 5 h 5",
        )
    }

    val Shuffle: ImageVector by lazy {
        lucide(
            "shuffle",
            "m 18 14 4 4 -4 4",
            "m 18 2 4 4 -4 4",
            "M 2 18 h 1.973 a 4 4 0 0 0 3.3 -1.7 l 5.454 -8.6 a 4 4 0 0 1 3.3 -1.7 H 22",
            "M 2 6 h 1.972 a 4 4 0 0 1 3.6 2.2",
            "M 22 18 h -6.041 a 4 4 0 0 1 -3.3 -1.8 l -.359 -.45",
        )
    }

    val Dices: ImageVector by lazy {
        lucide(
            "dices",
            "M 4 10 h 8 a 2 2 0 0 1 2 2 v 8 a 2 2 0 0 1 -2 2 h -8 a 2 2 0 0 1 -2 -2 v -8 a 2 2 0 0 1 2 -2 Z",
            "m 17.92 14 3.5 -3.5 a 2.24 2.24 0 0 0 0 -3 l -5 -4.92 a 2.24 2.24 0 0 0 -3 0 L 10 6",
            "M 6 18 h .01",
            "M 10 14 h .01",
            "M 15 6 h .01",
            "M 18 9 h .01",
        )
    }

    val Search: ImageVector by lazy {
        lucide(
            "search",
            "m 21 21 -4.34 -4.34",
            "M 3 11 a 8 8 0 1 0 16 0 a 8 8 0 1 0 -16 0 Z",
        )
    }

    val House: ImageVector by lazy {
        lucide(
            "house",
            "M 15 21 v -8 a 1 1 0 0 0 -1 -1 h -4 a 1 1 0 0 0 -1 1 v 8",
            "M 3 10 a 2 2 0 0 1 .709 -1.528 l 7 -6 a 2 2 0 0 1 2.582 0 l 7 6 A 2 2 0 0 1 21 10 v 9 a 2 2 0 0 1 -2 2 H 5 a 2 2 0 0 1 -2 -2 z",
        )
    }

    val Layers: ImageVector by lazy {
        lucide(
            "layers",
            "M 12.83 2.18 a 2 2 0 0 0 -1.66 0 L 2.6 6.08 a 1 1 0 0 0 0 1.83 l 8.58 3.91 a 2 2 0 0 0 1.66 0 l 8.58 -3.9 a 1 1 0 0 0 0 -1.83 z",
            "M 2 12 a 1 1 0 0 0 .58 .91 l 8.6 3.91 a 2 2 0 0 0 1.65 0 l 8.58 -3.9 A 1 1 0 0 0 22 12",
            "M 2 17 a 1 1 0 0 0 .58 .91 l 8.6 3.91 a 2 2 0 0 0 1.65 0 l 8.58 -3.9 A 1 1 0 0 0 22 17",
        )
    }

    val Settings: ImageVector by lazy {
        lucide(
            "settings",
            "M 9.671 4.136 a 2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1 -2.33 4.033 2.34 2.34 0 0 0 -3.319 1.915 2.34 2.34 0 0 1 -4.659 0 2.34 2.34 0 0 0 -3.32 -1.915 2.34 2.34 0 0 1 -2.33 -4.033 2.34 2.34 0 0 0 0 -3.831 A 2.34 2.34 0 0 1 6.35 6.051 a 2.34 2.34 0 0 0 3.319 -1.915",
            "M 9 12 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
        )
    }

    val LogOut: ImageVector by lazy {
        lucide(
            "log-out",
            "m 16 17 5 -5 -5 -5",
            "M 21 12 H 9",
            "M 9 21 H 5 a 2 2 0 0 1 -2 -2 V 5 a 2 2 0 0 1 2 -2 h 4",
        )
    }

    val Users: ImageVector by lazy {
        lucide(
            "users",
            "M 16 21 v -2 a 4 4 0 0 0 -4 -4 H 6 a 4 4 0 0 0 -4 4 v 2",
            "M 16 3.128 a 4 4 0 0 1 0 7.744",
            "M 22 21 v -2 a 4 4 0 0 0 -3 -3.87",
            "M 5 7 a 4 4 0 1 0 8 0 a 4 4 0 1 0 -8 0 Z",
        )
    }

    val Plus: ImageVector by lazy {
        lucide(
            "plus",
            "M 5 12 h 14",
            "M 12 5 v 14",
        )
    }

    val Check: ImageVector by lazy {
        lucide(
            "check",
            "M 20 6 9 17 l -5 -5",
        )
    }

    val Clock: ImageVector by lazy {
        lucide(
            "clock",
            "M 2 12 a 10 10 0 1 0 20 0 a 10 10 0 1 0 -20 0 Z",
            "M 12 6 v 6 l 4 2",
        )
    }

    val X: ImageVector by lazy {
        lucide(
            "x",
            "M 18 6 6 18",
            "m 6 6 12 12",
        )
    }

    val Delete: ImageVector by lazy {
        lucide(
            "delete",
            "M 10 5 a 2 2 0 0 0 -1.344 .519 l -6.328 5.74 a 1 1 0 0 0 0 1.481 l 6.328 5.741 A 2 2 0 0 0 10 19 h 10 a 2 2 0 0 0 2 -2 V 7 a 2 2 0 0 0 -2 -2 z",
            "m 12 9 6 6",
            "m 18 9 -6 6",
        )
    }

    val Server: ImageVector by lazy {
        lucide(
            "server",
            "M 4 2 h 16 a 2 2 0 0 1 2 2 v 4 a 2 2 0 0 1 -2 2 h -16 a 2 2 0 0 1 -2 -2 v -4 a 2 2 0 0 1 2 -2 Z",
            "M 4 14 h 16 a 2 2 0 0 1 2 2 v 4 a 2 2 0 0 1 -2 2 h -16 a 2 2 0 0 1 -2 -2 v -4 a 2 2 0 0 1 2 -2 Z",
            "M 6 6 L 6.01 6",
            "M 6 18 L 6.01 18",
        )
    }

    val RefreshCw: ImageVector by lazy {
        lucide(
            "refresh-cw",
            "M 3 12 a 9 9 0 0 1 9 -9 9.75 9.75 0 0 1 6.74 2.74 L 21 8",
            "M 21 3 v 5 h -5",
            "M 21 12 a 9 9 0 0 1 -9 9 9.75 9.75 0 0 1 -6.74 -2.74 L 3 16",
            "M 8 16 H 3 v 5",
        )
    }

    val Film: ImageVector by lazy {
        lucide(
            "film",
            "M 5 3 h 14 a 2 2 0 0 1 2 2 v 14 a 2 2 0 0 1 -2 2 h -14 a 2 2 0 0 1 -2 -2 v -14 a 2 2 0 0 1 2 -2 Z",
            "M 7 3 v 18",
            "M 3 7.5 h 4",
            "M 3 12 h 18",
            "M 3 16.5 h 4",
            "M 17 3 v 18",
            "M 17 7.5 h 4",
            "M 17 16.5 h 4",
        )
    }

    val Tv: ImageVector by lazy {
        lucide(
            "tv",
            "m 17 2 -5 5 -5 -5",
            "M 4 7 h 16 a 2 2 0 0 1 2 2 v 11 a 2 2 0 0 1 -2 2 h -16 a 2 2 0 0 1 -2 -2 v -11 a 2 2 0 0 1 2 -2 Z",
        )
    }

    val MonitorPlay: ImageVector by lazy {
        lucide(
            "monitor-play",
            "M 15.033 9.44 a .647 .647 0 0 1 0 1.12 l -4.065 2.352 a .645 .645 0 0 1 -.968 -.56 V 7.648 a .645 .645 0 0 1 .967 -.56 z",
            "M 12 17 v 4",
            "M 8 21 h 8",
            "M 4 3 h 16 a 2 2 0 0 1 2 2 v 10 a 2 2 0 0 1 -2 2 h -16 a 2 2 0 0 1 -2 -2 v -10 a 2 2 0 0 1 2 -2 Z",
        )
    }

    val ArrowLeftRight: ImageVector by lazy {
        lucide(
            "arrow-left-right",
            "M 8 3 L 4 7 l 4 4",
            "M 4 7 h 16",
            "m 16 21 4 -4 -4 -4",
            "M 20 17 H 4",
        )
    }

    val Library: ImageVector by lazy {
        lucide(
            "library",
            "m 16 6 4 14",
            "M 12 6 v 14",
            "M 8 8 v 12",
            "M 4 4 v 16",
        )
    }

    val Info: ImageVector by lazy {
        lucide(
            "info",
            "M 2 12 a 10 10 0 1 0 20 0 a 10 10 0 1 0 -20 0 Z",
            "M 12 16 v -4",
            "M 12 8 h .01",
        )
    }

    val Pin: ImageVector by lazy {
        lucide(
            "pin",
            "M 12 17 v 5",
            "M 9 10.76 a 2 2 0 0 1 -1.11 1.79 l -1.78 .9 A 2 2 0 0 0 5 15.24 V 16 a 1 1 0 0 0 1 1 h 12 a 1 1 0 0 0 1 -1 v -.76 a 2 2 0 0 0 -1.11 -1.79 l -1.78 -.9 A 2 2 0 0 1 15 10.76 V 7 a 1 1 0 0 1 1 -1 2 2 0 0 0 0 -4 H 8 a 2 2 0 0 0 0 4 1 1 0 0 1 1 1 z",
        )
    }

    val PinOff: ImageVector by lazy {
        lucide(
            "pin-off",
            "M 12 17 v 5",
            "M 15 9.34 V 7 a 1 1 0 0 1 1 -1 2 2 0 0 0 0 -4 H 7.89",
            "m 2 2 20 20",
            "M 9 9 v 1.76 a 2 2 0 0 1 -1.11 1.79 l -1.78 .9 A 2 2 0 0 0 5 15.24 V 16 a 1 1 0 0 0 1 1 h 11",
        )
    }

    val ChevronRight: ImageVector by lazy {
        lucide(
            "chevron-right",
            "m 9 18 6 -6 -6 -6",
        )
    }

    val CircleAlert: ImageVector by lazy {
        lucide(
            "circle-alert",
            "M 2 12 a 10 10 0 1 0 20 0 a 10 10 0 1 0 -20 0 Z",
            "M 12 8 L 12 12",
            "M 12 16 L 12.01 16",
        )
    }

    val Clapperboard: ImageVector by lazy {
        lucide(
            "clapperboard",
            "m 12.296 3.464 3.02 3.956",
            "M 20.2 6 3 11 l -.9 -2.4 c -.3 -1.1 .3 -2.2 1.3 -2.5 l 13.5 -4 c 1.1 -.3 2.2 .3 2.5 1.3 z",
            "M 3 11 h 18 v 8 a 2 2 0 0 1 -2 2 H 5 a 2 2 0 0 1 -2 -2 z",
            "m 6.18 5.276 3.1 3.899",
        )
    }

    val LoaderCircle: ImageVector by lazy {
        lucide(
            "loader-circle",
            "M 21 12 a 9 9 0 1 1 -6.219 -8.56",
        )
    }

    val PartyPopper: ImageVector by lazy {
        lucide(
            "party-popper",
            "M 5.8 11.3 L 2 22 l 10.7 -3.79",
            "M 4 3 h .01",
            "M 22 8 h .01",
            "M 15 2 h .01",
            "M 22 20 h .01",
            "M 22 2 l -2.24 .75 a 2.9 2.9 0 0 0 -1.96 3.12 c .1 .86 -.57 1.63 -1.45 1.63 h -.38 c -.86 0 -1.6 .6 -1.76 1.44 L 14 10",
            "M 22 13 l -.82 -.33 c -.86 -.34 -1.82 .2 -1.98 1.11 c -.11 .7 -.72 1.22 -1.43 1.22 H 17",
            "M 11 2 l .33 .82 c .34 .86 -.2 1.82 -1.11 1.98 C 9.52 4.9 9 5.52 9 6.23 V 7",
            "M 11 13 c 1.93 1.93 2.83 4.17 2 5 c -.83 .83 -3.07 -.07 -5 -2 c -1.93 -1.93 -2.83 -4.17 -2 -5 c .83 -.83 3.07 .07 5 2 Z",
        )
    }

    val Laugh: ImageVector by lazy {
        lucide(
            "laugh",
            "M 15 10 V 9",
            "M 7.084 14.302 a 5.12 5.12 0 0 0 9.833 0 a .24 .24 0 0 0 -.235 -.302 H 7.32 a .24 .24 0 0 0 -.235 .302",
            "M 9 10 V 9",
            "M 2 12 a 10 10 0 1 0 20 0 a 10 10 0 1 0 -20 0 Z",
        )
    }

    val Frown: ImageVector by lazy {
        lucide(
            "frown",
            "M 15 10 V 9",
            "M 9 10 V 9",
            "M 9 16 a 5 5 0 0 1 6 0",
            "M 2 12 a 10 10 0 1 0 20 0 a 10 10 0 1 0 -20 0 Z",
        )
    }

    val Sparkles: ImageVector by lazy {
        lucide(
            "sparkles",
            "M 11.017 2.814 a 1 1 0 0 1 1.966 0 l 1.051 5.558 a 2 2 0 0 0 1.594 1.594 l 5.558 1.051 a 1 1 0 0 1 0 1.966 " +
                "l -5.558 1.051 a 2 2 0 0 0 -1.594 1.594 l -1.051 5.558 a 1 1 0 0 1 -1.966 0 l -1.051 -5.558 " +
                "a 2 2 0 0 0 -1.594 -1.594 l -5.558 -1.051 a 1 1 0 0 1 0 -1.966 l 5.558 -1.051 a 2 2 0 0 0 1.594 -1.594 z",
            "M 20 2 v 4",
            "M 22 4 h -4",
            "M 2 20 a 2 2 0 1 0 4 0 a 2 2 0 1 0 -4 0 Z",
        )
    }

    val Flame: ImageVector by lazy {
        lucide(
            "flame",
            "M 12 3 q 1 4 4 6.5 t 3 5.5 a 1 1 0 0 1 -14 0 a 5 5 0 0 1 1 -3 a 1 1 0 0 0 5 0 c 0 -2 -1.5 -3 -1.5 -5 q 0 -2 2.5 -4",
        )
    }

    val MessageSquare: ImageVector by lazy {
        lucide(
            "message-square",
            "M 22 17 a 2 2 0 0 1 -2 2 H 6.828 a 2 2 0 0 0 -1.414 .586 l -2.202 2.202 A .71 .71 0 0 1 2 21.286 V 5 " +
                "a 2 2 0 0 1 2 -2 h 16 a 2 2 0 0 1 2 2 z",
        )
    }

    val Quote: ImageVector by lazy {
        lucide(
            "quote",
            "M 16 3 a 2 2 0 0 0 -2 2 v 6 a 2 2 0 0 0 2 2 1 1 0 0 1 1 1 v 1 a 2 2 0 0 1 -2 2 1 1 0 0 0 -1 1 v 2 a 1 1 0 0 0 1 1 6 6 0 0 0 6 -6 V 5 a 2 2 0 0 0 -2 -2 z",
            "M 5 3 a 2 2 0 0 0 -2 2 v 6 a 2 2 0 0 0 2 2 1 1 0 0 1 1 1 v 1 a 2 2 0 0 1 -2 2 1 1 0 0 0 -1 1 v 2 a 1 1 0 0 0 1 1 6 6 0 0 0 6 -6 V 5 a 2 2 0 0 0 -2 -2 z",
        )
    }

    val Bookmark: ImageVector by lazy {
        lucide(
            "bookmark",
            "M 17 3 a 2 2 0 0 1 2 2 v 15 a 1 1 0 0 1 -1.496 .868 l -4.512 -2.578 a 2 2 0 0 0 -1.984 0 l -4.512 2.578 A 1 1 0 0 1 5 20 V 5 a 2 2 0 0 1 2 -2 z",
        )
    }

    val BookMarked: ImageVector by lazy {
        lucide(
            "book-bookmark",
            "M 10 2 v 7.751 a .25 .25 0 00.407 .195 l 2.28 -1.834 a .5 .5 0 01.627 0 l 2.28 1.834 A .25 .25 0 0016 9.751 V 2",
            "M 4 19.5 v -15 A 2.5 2.5 0 016.5 2 H 19 a 1 1 0 011 1 v 18 a 1 1 0 01 -1 1 H 6.5 a 1 1 0 010 -5 H 20",
        )
    }

    val Scissors: ImageVector by lazy {
        lucide(
            "scissors",
            "M 3 6 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 8.12 8.12 12 12",
            "M 20 4 8.12 15.88",
            "M 3 18 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 14.8 14.8 20 20",
        )
    }

    val Settings2: ImageVector by lazy {
        lucide(
            "settings-2",
            "M 14 17 H 5",
            "M 19 7 h -9",
            "M 14 17 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 4 7 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
        )
    }

    val CalendarClock: ImageVector by lazy {
        lucide(
            "calendar-clock",
            "M 16 2 v 3",
            "M 17 15.5 v 1.7 l 1 .625",
            "M 21 8.936 V 5 a 2 2 0 00 -2 -2 H 5 a 2 2 0 00 -2 2 v 14 a 2 2 0 002 2 h 3.935",
            "M 3 9 h 9.873",
            "M 8 2 v 3",
            "M 12 17 a 5 5 0 1 0 10 0 a 5 5 0 1 0 -10 0 Z",
        )
    }

    val Pencil: ImageVector by lazy {
        lucide(
            "pencil",
            "M 21.174 6.812 a 1 1 0 0 0 -3.986 -3.987 L 3.842 16.174 a 2 2 0 0 0 -.5 .83 l -1.321 4.352 a .5 .5 0 0 0 .623 .622 l 4.353 -1.32 a 2 2 0 0 0 .83 -.497 z",
            "m 15 5 4 4",
        )
    }

    val Trash2: ImageVector by lazy {
        lucide(
            "trash",
            "M 10 11 v 6",
            "M 14 11 v 6",
            "M 19 6 v 14 a 2 2 0 0 1 -2 2 H 7 a 2 2 0 0 1 -2 -2 V 6",
            "M 3 6 h 18",
            "M 8 6 V 4 a 2 2 0 0 1 2 -2 h 4 a 2 2 0 0 1 2 2 v 2",
        )
    }

    val Gauge: ImageVector by lazy {
        lucide(
            "gauge",
            "m 12 14 4 -4",
            "M 3.34 19 a 10 10 0 1 1 17.32 0",
        )
    }

    val Headphones: ImageVector by lazy {
        lucide(
            "headphones",
            "M 3 14 h 3 a 2 2 0 0 1 2 2 v 3 a 2 2 0 0 1 -2 2 H 5 a 2 2 0 0 1 -2 -2 v -7 a 9 9 0 0 1 18 0 v 7 a 2 2 0 0 1 -2 2 h -1 a 2 2 0 0 1 -2 -2 v -3 a 2 2 0 0 1 2 -2 h 3",
        )
    }

    val Repeat: ImageVector by lazy {
        lucide(
            "repeat",
            "m 17 2 4 4 -4 4",
            "M 3 11 v -1 a 4 4 0 0 1 4 -4 h 14",
            "m 7 22 -4 -4 4 -4",
            "M 21 13 v 1 a 4 4 0 0 1 -4 4 H 3",
        )
    }

    val Captions: ImageVector by lazy {
        lucide(
            "captions",
            "M 5 5 h 14 a 2 2 0 0 1 2 2 v 10 a 2 2 0 0 1 -2 2 h -14 a 2 2 0 0 1 -2 -2 v -10 a 2 2 0 0 1 2 -2 Z",
            "M 7 15 h 4 M 15 15 h 2 M 7 11 h 2 M 13 11 h 4",
        )
    }

    val SkipForward: ImageVector by lazy {
        lucide(
            "skip-forward",
            "M 21 4 v 16",
            "M 6.029 4.285 A 2 2 0 0 0 3 6 v 12 a 2 2 0 0 0 3.029 1.715 l 9.997 -5.998 a 2 2 0 0 0 .003 -3.432 z",
        )
    }

    val History: ImageVector by lazy {
        lucide(
            "rotate-ccw-clock",
            "M 3 12 a 9 9 0 1 0 9 -9 9.75 9.75 0 0 0 -6.74 2.74 L 3 8",
            "M 3 3 v 5 h 5",
            "M 12 7 v 5 l 4 2",
        )
    }

    val SearchX: ImageVector by lazy {
        lucide(
            "search-x",
            "m 13.5 8.5 -5 5",
            "m 8.5 8.5 5 5",
            "M 3 11 a 8 8 0 1 0 16 0 a 8 8 0 1 0 -16 0 Z",
            "m 21 21 -4.3 -4.3",
        )
    }

    val Share2: ImageVector by lazy {
        lucide(
            "share-2",
            "M 15 5 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 3 12 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 15 19 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0 Z",
            "M 8.59 13.51 L 15.42 17.49",
            "M 15.41 6.51 L 8.59 10.49",
        )
    }

    val Link: ImageVector by lazy {
        lucide(
            "link",
            "m 11 6 1.5 -1.5 a 5 5 0 018.415 3.51 A 5 5 0 0119.5 11.5 L 18 13",
            "m 13 18 -1.5 1.5 a 5 5 0 01 -8.415 -3.51 A 5 5 0 014.5 12.5 L 6 11",
            "m 9 15 6 -6",
        )
    }

    val ChartColumn: ImageVector by lazy {
        lucide(
            "chart-column",
            "M 3 3 v 16 a 2 2 0 0 0 2 2 h 16",
            "M 18 17 V 9",
            "M 13 17 V 5",
            "M 8 17 v -3",
        )
    }

    val Type: ImageVector by lazy {
        lucide(
            "type",
            "M 12 4 v 16",
            "M 4 7 V 5 a 1 1 0 0 1 1 -1 h 14 a 1 1 0 0 1 1 1 v 2",
            "M 9 20 h 6",
        )
    }

    val Disc3: ImageVector by lazy {
        lucide(
            "disc-3",
            "M 2 12 a 10 10 0 1 0 20 0 a 10 10 0 1 0 -20 0 Z",
            "M 6 12 c 0 -1.7 .7 -3.2 1.8 -4.2",
            "M 10 12 a 2 2 0 1 0 4 0 a 2 2 0 1 0 -4 0 Z",
            "M 18 12 c 0 1.7 -.7 3.2 -1.8 4.2",
        )
    }

    val Activity: ImageVector by lazy {
        lucide(
            "activity",
            "M 22 12 h -2.48 a 2 2 0 0 0 -1.93 1.46 l -2.35 8.36 a .25 .25 0 0 1 -.48 0 L 9.24 2.18 a .25 .25 0 0 0 -.48 0 l -2.35 8.36 A 2 2 0 0 1 4.49 12 H 2",
        )
    }

    val Download: ImageVector by lazy {
        lucide(
            "download",
            "M 12 15 V 3",
            "M 21 15 v 4 a 2 2 0 0 1 -2 2 H 5 a 2 2 0 0 1 -2 -2 v -4",
            "m 7 10 5 5 5 -5",
        )
    }

    val Minus: ImageVector by lazy {
        lucide(
            "minus",
            "M 5 12 h 14",
        )
    }

    val UserRound: ImageVector by lazy {
        lucide(
            "user-round",
            "M 7 8 a 5 5 0 1 0 10 0 a 5 5 0 1 0 -10 0 Z",
            "M 20 21 a 8 8 0 0 0 -16 0",
        )
    }

    val ChevronDown: ImageVector by lazy {
        lucide(
            "chevron-down",
            "m 6 9 6 6 6 -6",
        )
    }
    val SlidersHorizontal: ImageVector by lazy {
        lucide(
            "sliders-horizontal",
            "M10 5H3",
            "M12 19H3",
            "M14 3v4",
            "M16 17v4",
            "M21 12h-9",
            "M21 19h-5",
            "M21 5h-7",
            "M8 10v4",
            "M8 12H3",
        )
    }

    val Tag: ImageVector by lazy {
        lucide(
            "tag",
            "M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z",
            "M 7 7.5 a 0.5 0.5 0 1 0 1 0 a 0.5 0.5 0 1 0 -1 0",
        )
    }

    val LayoutGrid: ImageVector by lazy {
        lucide(
            "layout-grid",
            "M 4 3 h 5 a 1 1 0 0 1 1 1 v 5 a 1 1 0 0 1 -1 1 h -5 a 1 1 0 0 1 -1 -1 v -5 a 1 1 0 0 1 1 -1 z",
            "M 15 3 h 5 a 1 1 0 0 1 1 1 v 5 a 1 1 0 0 1 -1 1 h -5 a 1 1 0 0 1 -1 -1 v -5 a 1 1 0 0 1 1 -1 z",
            "M 15 14 h 5 a 1 1 0 0 1 1 1 v 5 a 1 1 0 0 1 -1 1 h -5 a 1 1 0 0 1 -1 -1 v -5 a 1 1 0 0 1 1 -1 z",
            "M 4 14 h 5 a 1 1 0 0 1 1 1 v 5 a 1 1 0 0 1 -1 1 h -5 a 1 1 0 0 1 -1 -1 v -5 a 1 1 0 0 1 1 -1 z",
        )
    }

    val MicVocal: ImageVector by lazy {
        lucide(
            "mic-vocal",
            "m11 7.601-5.994 8.19a1 1 0 0 0 .1 1.298l.817.818a1 1 0 0 0 1.314.087L15.09 12",
            "M16.5 21.174C15.5 20.5 14.372 20 13 20c-2.058 0-3.928 2.356-6 2-2.072-.356-2.775-3.369-1.5-4.5",
            "M 11 7 a 5 5 0 1 0 10 0 a 5 5 0 1 0 -10 0",
        )
    }

    val ListMusic: ImageVector by lazy {
        lucide(
            "list-music",
            "M16 5H3",
            "M11 12H3",
            "M11 19H3",
            "M21 16V5",
            "M 15 16 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0",
        )
    }

    val Ellipsis: ImageVector by lazy {
        lucide(
            "ellipsis",
            "M 11 12 a 1 1 0 1 0 2 0 a 1 1 0 1 0 -2 0",
            "M 18 12 a 1 1 0 1 0 2 0 a 1 1 0 1 0 -2 0",
            "M 4 12 a 1 1 0 1 0 2 0 a 1 1 0 1 0 -2 0",
        )
    }

    val Eye: ImageVector by lazy {
        lucide(
            "eye",
            "M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0",
            "M 9 12 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0",
        )
    }

    val EyeOff: ImageVector by lazy {
        lucide(
            "eye-off",
            "M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49",
            "M14.084 14.158a3 3 0 0 1-4.242-4.242",
            "M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143",
            "m2 2 20 20",
        )
    }

    val FileVideoCamera: ImageVector by lazy {
        lucide(
            "file-video-camera",
            "M4 12V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.706.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2",
            "M14 2v5a1 1 0 0 0 1 1h5",
            "m10 17.843 3.033-1.755a.64.64 0 0 1 .967.56v4.704a.65.65 0 0 1-.967.56L10 20.157",
            "M 4 16 h 5 a 1 1 0 0 1 1 1 v 4 a 1 1 0 0 1 -1 1 h -5 a 1 1 0 0 1 -1 -1 v -4 a 1 1 0 0 1 1 -1 z",
        )
    }

    val AudioLines: ImageVector by lazy {
        lucide("audio-lines", "M2 10v3", "M6 6v11", "M10 3v18", "M14 8v7", "M18 5v13", "M22 10v3")
    }

    val ScanSearch: ImageVector by lazy {
        lucide(
            "scan-search",
            "M3 7V5a2 2 0 0 1 2-2h2",
            "M17 3h2a2 2 0 0 1 2 2v2",
            "M21 17v2a2 2 0 0 1-2 2h-2",
            "M7 21H5a2 2 0 0 1-2-2v-2",
            "M 9 12 a 3 3 0 1 0 6 0 a 3 3 0 1 0 -6 0",
            "m16 16-1.9-1.9",
        )
    }

    val FolderPlus: ImageVector by lazy {
        lucide(
            "folder-plus",
            "M12 10v6",
            "M9 13h6",
            "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z",
        )
    }

    val ListPlus: ImageVector by lazy {
        lucide("list-plus", "M11 12H3", "M16 6H3", "M16 18H3", "M18 9v6", "M21 12h-6")
    }
}

private const val STAR_PATH =
    "M 11.525 2.295 a .53 .53 0 0 1 .95 0 l 2.31 4.679 a 2.123 2.123 0 0 0 1.595 1.16 l 5.166 .756 a .53 .53 0 0 1 .294 .904 l -3.736 3.638 a 2.123 2.123 0 0 0 -.611 1.878 l .882 5.14 a .53 .53 0 0 1 -.771 .56 l -4.618 -2.428 a 2.122 2.122 0 0 0 -1.973 0 L 6.396 21.01 a .53 .53 0 0 1 -.77 -.56 l .881 -5.139 a 2.122 2.122 0 0 0 -.611 -1.879 L 2.16 9.795 a .53 .53 0 0 1 .294 -.906 l 5.165 -.755 a 2.122 2.122 0 0 0 1.597 -1.16 z"

private const val HEART_PATH =
    "M 2 9.5 a 5.5 5.5 0 0 1 9.591 -3.676 .56 .56 0 0 0 .818 0 A 5.49 5.49 0 0 1 22 9.5 c 0 2.29 -1.5 4 -3 5.5 l -5.492 5.313 a 2 2 0 0 1 -3 .019 L 5 15 c -1.5 -1.5 -3 -3.2 -3 -5.5"

private fun lucide(name: String, vararg paths: String, filled: Boolean = false): ImageVector {
    val builder = ImageVector.Builder(name = name, defaultWidth = 24.dp, defaultHeight = 24.dp, viewportWidth = 24f, viewportHeight = 24f)
    paths.forEach { data ->
        builder.addPath(
            pathData = addPathNodes(data),
            fill = if (filled) SolidColor(Color.Black) else null,
            stroke = SolidColor(Color.Black),
            strokeLineWidth = 2f,
            strokeLineCap = StrokeCap.Round,
            strokeLineJoin = StrokeJoin.Round,
        )
    }
    return builder.build()
}
