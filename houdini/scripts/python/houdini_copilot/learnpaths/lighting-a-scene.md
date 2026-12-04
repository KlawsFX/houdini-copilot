---
title: Lighting a scene
level: intermediate
summary: Light a subject like a senior artist: one motivated key, contrast in stops, a rim, warm against cool, time of day and atmosphere.
nodes: Lop/light, Lop/distantlight, Lop/domelight, Lop/karmaphysicalsky, Lop/karmafogbox, Lop/camera
---
## One motivated key
Goal: one key light, placed to the side or behind.
Concepts: Lop/light, motivating source, key light, camera axis, Enable Look At, Exposure
Done when: exactly one light is at least 1.5 stops brighter (exposure) than every other, and its direction is 45 to 150 degrees off the camera axis.

## Contrast in stops
Goal: a fill that sets the mood by its ratio to the key.
Concepts: fill light, key to fill ratio, stops, Exposure, Normalize Power, 2:1 and 4:1
Done when: a fill light exists on the opposite side from the key with an exposure 1 to 2 stops under the key, and Normalize Power is on for both.

## Separate with a rim
Goal: a narrow light that cuts the subject from the background.
Concepts: rim light, separation, Look At Primitive, light size, value bands, Lop/light
Done when: a third light sits behind the subject, opposite the key, at least 120 degrees off the camera axis, with an exposure at or above the key and a smaller width or radius than the key.

## Warm against cool
Goal: colour contrast from temperature.
Concepts: Enable Color Temperature, Color Temperature, daylight 5600 K, tungsten 2700 K, warm key, cool fill
Done when: Enable Color Temperature is on for key and fill, the key is at least 1500 K lower than the fill, and the key lies between 2700 and 5600 K.

## Time of day
Goal: midday sun, then golden hour.
Concepts: Lop/karmaphysicalsky, Solar Altitude, Solar Azimuth, Sun Exposure, Sky Exposure, Turbidity
Done when: a physical sky exists with Solar Altitude 6 degrees or less, an azimuth 90 to 150 degrees off the camera axis, and Sky Exposure at least 2 stops under Sun Exposure.

## Atmosphere and shafts
Goal: light shafts from a hard backlight in haze.
Concepts: Lop/karmafogbox, Density, Scattering Phase, Uniform Scale, hard source, Lop/distantlight
Done when: a fog box exists with density under 0.05 and a positive phase, and one light faces the camera at 120 to 160 degrees off the axis.

## One scene, two moods
Goal: one scene relit for overcast day and night.
Concepts: Lop/domelight, overcast, practicals, 2700 K, moon light, falloff
Done when: two lighting setups exist for the scene, one with a dome at 6500 to 7500 K and no sun, one with a dome at 9000 K or higher plus at least one practical at 3000 K or lower that is 3 or more stops above that dome.

Exercise: Relight one scene twice, overcast day and night with practicals, using the recipes. Each needs a motivated key, a stated ratio and a rim.
