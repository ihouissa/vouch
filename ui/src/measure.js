// Lengths are stored in metres. Show small parts in millimetres, as drawings do.
// Keep a thousandth of a millimetre: a rounded size can hide the change that a person approves.
const small = new Set([
  'thickness',
  'roof_thickness',
  'wall_thickness',
  'plate_length',
  'plate_width',
  'plate_thickness',
  'bolt_diameter',
  'bolt_length',
  'bolt_edge',
  'frame_width',
  'frame_depth',
])
const digits = (n, places) => n.toLocaleString('en-NZ', { maximumFractionDigits: places })

export const lengthText = (key, metres) =>
  small.has(key) ? digits(metres * 1000, 3) + ' mm' : digits(metres, 6) + ' m'

// Overall size of a part. A tenth of a millimetre keeps calculated lengths readable.
export const sizeText = (size) => size.map((n) => digits(n, 4)).join(' × ')
