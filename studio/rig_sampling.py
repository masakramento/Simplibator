"""Sample the canvas-space forward kinematics used by the rig editor."""
import math


def mix(a, b, t):
    return a + (b-a)*t


def lerp(a, b, t):
    return (mix(a[0],b[0],t),mix(a[1],b[1],t))


def plan(rig):
    points = {p["id"]:(p["x"],p["y"]) for p in rig["points"]}
    bones = {b["id"]:b for b in rig["bones"]}
    ordered = {}
    def add(uid):
        if uid in ordered:
            return
        bone = bones[uid]
        if bone["parent"]:
            add(bone["parent"])
        a,b = points[bone["a"]],points[bone["b"]]
        dx,dy = b[0]-a[0],b[1]-a[1]
        ordered[uid] = (bone, a, b, math.atan2(dy,dx), math.hypot(dx,dy))
    for uid in bones:
        add(uid)
    return ordered


def sample_track(track, clip, time):
    if not track or not track["keys"]:
        return (0,0,0,1)
    elapsed = max(0,time)*track["speed"]
    length = clip["duration"]
    if clip["loop"] and elapsed > 0:
        remainder = elapsed % length
        elapsed = length if remainder < 1e-7 else remainder
    else:
        elapsed = min(elapsed,length)
    def fields(key):
        return tuple(key[k] for k in ("x","y","angle","length"))
    previous_time, previous = 0,(0,0,0,1)
    for key in sorted(track["keys"], key=lambda item:item["time"]):
        end = fields(key)
        if elapsed == key["time"]:
            return end
        if elapsed < key["time"]:
            progress = (elapsed-previous_time)/(key["time"]-previous_time)
            alpha = progress*progress*(3-2*progress)
            return tuple(mix(a,b,alpha) for a,b in zip(previous,end))
        previous_time,previous = key["time"],end
    return previous


def sample(ordered, clip, time):
    world = {}
    for uid,(bone,rest_a,_,rest_angle,rest_length) in ordered.items():
        offset_x,offset_y,theta,scale = sample_track(clip["tracks"].get(uid),clip,time) if clip else (0,0,0,1)
        parent = bone["parent"]
        if parent:
            _,parent_a,parent_b,parent_rest_angle,_ = ordered[parent]
            a,b,parent_angle,_ = world[parent]
            rest_anchor = lerp(parent_a,parent_b,bone["anchor"])
            anchor = lerp(a,b,bone["anchor"])
            turn = parent_angle-parent_rest_angle
            x,y = rest_a[0]-rest_anchor[0]+offset_x,rest_a[1]-rest_anchor[1]+offset_y
            cosine,sine = math.cos(turn),math.sin(turn)
            head = (anchor[0]+x*cosine-y*sine,anchor[1]+x*sine+y*cosine)
        else:
            head = (rest_a[0]+offset_x,rest_a[1]+offset_y)
            turn = 0
        angle, length = rest_angle+turn+theta,rest_length*scale
        tail = (head[0]+math.cos(angle)*length,head[1]+math.sin(angle)*length)
        world[uid] = (head,tail,angle,length)
    return world


def playback_duration(clip):
    speeds = [track["speed"] for track in clip["tracks"].values() if track["keys"]]
    duration = clip["duration"]
    if not speeds:
        return duration
    slowest = max(duration, duration/min(speeds))
    if not clip["loop"]:
        return slowest
    scaled = [round(s*20) for s in speeds]
    if not all(abs(s*20-i) < 1e-7 for s,i in zip(speeds,scaled)):
        return slowest
    return duration * (20/math.gcd(20,*scaled))
