#pragma once

#include <algorithm>
#include <cmath>

namespace StudioRunnerInput
{
struct Axes
{
    float x = 0, y = 0;
};

inline Axes Stick(float x, float y, float deadZone = .18f)
{
    const float length = std::hypot(x, y);
    if (!std::isfinite(length) || length <= deadZone) return {};
    const float scale = ((std::min)(length, 1.f) - deadZone) / ((1.f - deadZone) * length);
    return {x * scale, y * scale};
}

// Coordinates are measured in units of the viewport's shorter dimension.
// Each thumb keeps its role until release, even across the centre line.
class Gestures
{
    int moveFinger = -1, lookFinger = -1;
    Axes origin, previous, anchor, lastTap, movement, look;
    double began = 0, tapped = -1;
    bool dragged = false, jump = false;

    static float Distance(Axes a, Axes b) { return std::hypot(a.x - b.x, a.y - b.y); }

public:
    void Reset() { *this = {}; }

    void Press(int finger, Axes point, bool left, double now)
    {
        if (finger < 0 || finger == moveFinger || finger == lookFinger) return;
        if (left && moveFinger < 0)
        {
            moveFinger = finger;
            origin = point;
        }
        else if (!left && lookFinger < 0)
        {
            lookFinger = finger;
            previous = anchor = point;
            began = now;
            dragged = false;
        }
    }

    void Drag(int finger, Axes point)
    {
        if (finger < 0) return;
        if (finger == moveFinger)
            movement = Stick((point.x - origin.x) / .16f, (origin.y - point.y) / .16f, .10f);
        if (finger != lookFinger) return;
        if (Distance(point, anchor) > .022f) dragged = true;
        if (dragged)
        {
            look.x += point.x - previous.x;
            look.y += point.y - previous.y;
            previous = point;
        }
    }

    void Release(int finger, Axes point, double now)
    {
        if (finger < 0) return;
        if (finger == moveFinger)
        {
            moveFinger = -1;
            movement = {};
        }
        if (finger != lookFinger) return;
        lookFinger = -1;
        if (dragged || now - began > .22 || Distance(point, anchor) > .022f)
        {
            tapped = -1;
            return;
        }
        if (tapped >= 0 && now - tapped <= .35 && Distance(point, lastTap) <= .09f)
        {
            jump = true;
            tapped = -1;
        }
        else
        {
            tapped = now;
            lastTap = point;
        }
    }

    Axes Move() const { return movement; }
    Axes TakeLook() { const Axes result = look; look = {}; return result; }
    bool TakeJump() { const bool result = jump; jump = false; return result; }
};
}
