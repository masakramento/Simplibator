// Connections are explicit. Sharing a rest vertex alone never creates a parent.
export function orderBones(bones) {
  const children = new Map()
  const ordered = []
  for (const bone of bones) {
    if (bone.parent === null) {
      ordered.push(bone)
    } else {
      if (!children.has(bone.parent)) children.set(bone.parent, [])
      children.get(bone.parent).push(bone)
    }
  }
  for (let i = 0; i < ordered.length; i++) {
    for (const child of children.get(ordered[i].id) ?? []) ordered.push(child)
  }
  if (ordered.length !== bones.length) {
    throw new Error('Прив’язка містить цикл або невідому батьківську лінію.')
  }
  return ordered
}

export function bindBone(rig, id, parentId, anchor = 1) {
  const bone = rig.bones.find(b => b.id === id)
  if (!bone || !Number.isFinite(anchor) || anchor < 0 || anchor > 1) {
    throw new Error('Неправильне місце прив’язки.')
  }
  if (parentId !== null && !rig.bones.some(b => b.id === parentId)) {
    throw new Error('Батьківської лінії немає.')
  }
  orderBones(rig.bones.map(b => b === bone ? { ...b, parent: parentId } : b))
  bone.parent = parentId
  bone.anchor = anchor
  return bone
}
