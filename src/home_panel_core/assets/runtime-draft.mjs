// Logical edits only. The shared native validator remains authoritative.
const APPLIANCES = ['humidifier', 'socket'];
const APPLIANCE_READBACK = 'appliance-json-readback.v1';
const SOCKET_UNITS = {power:'W', voltage:'V', current:'A', energy:'kWh'};
const OWNED_FEATURES = ['widget.action', 'action-pages.v1', 'script-controls.v1', 'widget.sensor', 'sensor-groups.v1', 'widget.status', 'widget.light', 'widget.climate',
  ...APPLIANCES.map(k => 'widget.' + k)];
const ACTION_FIELDS = new Set(['entity', 'name', 'icon', 'interaction', 'enabled', 'allow_stop']);
const SENSOR_FIELDS = new Set(['entity', 'name', 'unit', 'device_class', 'group']);
const STATUS_FIELDS = new Set(['entity', 'name', 'device_class']);
const CLIMATE_FIELDS = new Set(['entity', 'name', 'unit']);
const CLIMATE_READBACK = 'climate-json-readback.v1';
const ENTITY = /^(script|scene|button|input_button)\.[a-z0-9_]+$/;
const ID = /^[a-z_][a-z0-9_]{0,63}$/;
const LIGHT_ENTITY = /^light\.[a-z0-9_]+$/;
const LIGHT_CAPABILITIES = ['light-readback-write.v1', 'light-runtime-source.v1', 'light-mixed-sources.v1', 'light-json-sources.v1'];
const JSON_LIGHT_TYPES = ['dimmer', 'color_temp', 'rgb', 'rgb_color_temp'];
const compact = widget => ['action', 'light', 'socket'].includes(widget?.type);
export class DraftError extends Error {
  constructor(code) { super(code); this.code = code; }
}
const fail = code => { throw new DraftError(code); };
export function identity(prefix) {
  const bytes = new Uint8Array(8);
  crypto.getRandomValues(bytes);
  return prefix + '_' + [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
}
export function move(items, from, to) {
  if (!Number.isInteger(from) || !Number.isInteger(to) || from < 0 || to < 0 || from >= items.length || to >= items.length) return;
  items.splice(to, 0, items.splice(from, 1)[0]);
}
export function normalizedDraft(document) {
  const doc = structuredClone(document);
  doc.requires = [...new Set([...doc.requires.filter(f => !OWNED_FEATURES.includes(f)),
    ...(doc.rooms.some(r => r.widgets.some(w => w.type === 'action')) ? ['widget.action'] : []),
    ...(doc.rooms.some(r => r.kind === 'actions') ? ['action-pages.v1'] : []),
    ...(doc.rooms.some(r => r.widgets.some(w => w.type === 'sensor')) ? ['widget.sensor'] : []),
    ...(doc.rooms.some(r => r.widgets.some(w => w.type === 'status')) ||
      doc.views?.some(v => v.definition.widgets.some(w => w.type === 'status')) ? ['widget.status'] : []),
    ...(doc.rooms.some(r => r.widgets.some(w => w.type === 'light')) ||
      doc.views?.some(v => v.definition.widgets.some(w => w.type === 'light')) ? ['widget.light'] : []),
    ...(doc.rooms.some(r => r.widgets.some(w => w.type === 'climate')) ? ['widget.climate'] : []),
    ...APPLIANCES.filter(k => doc.rooms.some(r => r.widgets.some(w => w.type === k))).map(k => 'widget.' + k),
    ...(doc.rooms.some(r => Object.keys(r.groups).length) ? ['sensor-groups.v1'] : []),
    ...(doc.rooms.some(r => r.widgets.some(w => w.type === 'action' && Object.hasOwn(w.settings, 'allow_stop'))) ? ['script-controls.v1'] : [])])].sort();
  return doc;
}
export function nextRevision(document, highWater) {
  const value = Math.max(document.revision, highWater);
  if (!Number.isInteger(value) || value < 1 || value >= 0xffffffff) fail('revision_limit');
  return value + 1;
}
export function actionCapacity(document) {
  const s = document.style.layout;
  const keys = ['page_padding', 'header_height', 'nav_button_height', 'control_row_padding', 'page_gap',
    'navigation_gap', 'card_gap', 'light_card_height', 'light_tile_columns'];
  if (keys.some(k => !Number.isInteger(s[k]) || s[k] < 0 || s[k] > 4096) || !s.light_card_height || !s.light_tile_columns) fail('geometry');
  const available = 480 - 2 * s.page_padding - s.header_height - s.nav_button_height -
    2 * s.control_row_padding - s.page_gap - s.navigation_gap;
  return Math.max(0, Math.floor((available + s.card_gap) / (s.light_card_height + s.card_gap))) * s.light_tile_columns;
}
export function editableAction(widget, caps) {
  return widget?.type === 'action' && Object.keys(widget.settings).every(k => ACTION_FIELDS.has(k)) &&
    ENTITY.test(widget.settings.entity) && (!widget.settings.icon || caps.validation.action_icons.includes(widget.settings.icon)) &&
    (!widget.settings.interaction || caps.validation.interactions.includes(widget.settings.interaction));
}
function text(value, maximum, empty = false) {
  if (typeof value !== 'string' || (!empty && !value.trim()) || /[\x00-\x1f\x7f-\x9f]/.test(value) ||
      [...value].some(c => c.length === 1 && c.charCodeAt(0) >= 0xd800 && c.charCodeAt(0) <= 0xdfff) ||
      new TextEncoder().encode(value).length > maximum) fail('text');
}
function feature(caps, name) { if (!caps.features.includes(name)) fail('capability'); }
export function supportsReading(kind, caps) {
  if (kind === 'climate') return caps.features.includes(CLIMATE_READBACK);
  return ['sensor', 'status'].includes(kind) && caps.features.includes('widget.' + kind) && caps.widget_types.includes(kind);
}
function readingSettings(settings, caps, kind) {
  if (!supportsReading(kind, caps)) fail('capability');
  const status = kind === 'status', climate = kind === 'climate';
  const fields = climate ? CLIMATE_FIELDS : status ? STATUS_FIELDS : SENSOR_FIELDS;
  if (!settings || Object.keys(settings).some(k => !fields.has(k))) fail('sensor_fields');
  text(settings.name, caps.limits.string_bytes);
  const pattern = climate ? /^climate\.[a-z0-9_]+$/ : status ? /^binary_sensor\.[a-z0-9_]+$/ : /^sensor\.[a-z0-9_]+$/;
  if (typeof settings.entity !== 'string' || !pattern.test(settings.entity) || settings.entity.length > 127) fail('entity');
  if (Object.hasOwn(settings, 'unit')) {
    if (climate && !['\u00b0C', '\u00b0F'].includes(settings.unit)) fail('climate_unit');
    text(settings.unit, caps.limits.string_bytes, true);
  }
  if (Object.hasOwn(settings, 'device_class')) text(settings.device_class, caps.limits.string_bytes);
  if (Object.hasOwn(settings, 'group')) {
    feature(caps, 'sensor-groups.v1');
    if (!ID.test(settings.group)) fail('group');
  }
}
export function editableReading(widget, caps) {
  if (!widget || Object.keys(widget).some(k => !['id', 'type', 'settings'].includes(k))) return false;
  try { readingSettings(widget.settings, caps, widget.type); return true; } catch { return false; }
}
export function editableSensor(widget, caps) {
  return widget?.type === 'sensor' && editableReading(widget, caps);
}
export function readOnlyLight(caps) {
  const light = caps?.validation?.read_only_light;
  if (!light || typeof light !== 'object' || Object.keys(light).length !== 3 ||
      typeof light.entity !== 'string' || light.entity.length > 127 || !LIGHT_ENTITY.test(light.entity) ||
      !Number.isInteger(light.min_color_temperature) || !Number.isInteger(light.max_color_temperature) ||
      light.min_color_temperature < 1 || light.min_color_temperature >= light.max_color_temperature ||
      light.max_color_temperature > 0x7fffffff) return null;
  const {entity, min_color_temperature, max_color_temperature} = light;
  return {entity, light_type:'rgb_color_temp', min_color_temperature, max_color_temperature};
}
export function supportsRuntimeLightSource(caps) {
  return !!jsonLightInventory(caps) || (!!readOnlyLight(caps) && LIGHT_CAPABILITIES.slice(0, 2).every(name => caps.features.includes(name)));
}
const supportsMixedLights = caps => supportsRuntimeLightSource(caps) && caps.features.includes(LIGHT_CAPABILITIES[2]);
function jsonLightInventory(caps) {
  const light = caps?.validation?.json_lights;
  if (!caps?.features?.includes(LIGHT_CAPABILITIES[3]) || readOnlyLight(caps) || !light ||
      !Array.isArray(light.profiles) || !light.profiles.length || new Set(light.profiles).size !== light.profiles.length ||
      !light.profiles.every(kind => JSON_LIGHT_TYPES.includes(kind)) ||
      !Number.isInteger(light.max_sources) || light.max_sources < 1 || light.max_sources > 4 ||
      light.max_sources > caps.limits.entity_bindings || !Number.isInteger(light.min_kelvin) ||
      !Number.isInteger(light.max_kelvin) || light.min_kelvin < 1000 || light.max_kelvin > 40000 ||
      light.min_kelvin >= light.max_kelvin) return null;
  return light;
}
const lightProfile = ({light_type = 'dimmer', min_color_temperature = 2700, max_color_temperature = 6500}) =>
  [light_type, min_color_temperature, max_color_temperature];
function matchesLightProfile(source, caps) {
  const inventory = jsonLightInventory(caps);
  if (inventory && source) {
    const [kind, min, max] = lightProfile(source);
    return Object.keys(source).every(key => ['entity', 'light_type', 'min_color_temperature', 'max_color_temperature'].includes(key)) &&
      typeof source.entity === 'string' && source.entity.length <= 127 && LIGHT_ENTITY.test(source.entity) &&
      inventory.profiles.includes(kind) && Number.isInteger(min) && Number.isInteger(max) && 1 <= min && min < max &&
      max <= 0x7fffffff && (!['color_temp', 'rgb_color_temp'].includes(kind) || (min >= inventory.min_kelvin && max <= inventory.max_kelvin));
  }
  const compiled = readOnlyLight(caps);
  if (!compiled || !source || Object.keys(source).length !== 4 ||
      source.light_type !== 'rgb_color_temp') return false;
  if (source.entity === compiled.entity) {
    return Object.entries(compiled).every(([key, value]) => source[key] === value);
  }
  return supportsRuntimeLightSource(caps) && typeof source.entity === 'string' &&
    source.entity.length <= 127 && LIGHT_ENTITY.test(source.entity) &&
    Number.isInteger(source.min_color_temperature) && Number.isInteger(source.max_color_temperature) &&
    1000 <= source.min_color_temperature && source.min_color_temperature < source.max_color_temperature &&
    source.max_color_temperature <= 40000;
}
export function editableLight(widget, caps) {
  if (widget?.type !== 'light' || !widget.settings ||
      Object.keys(widget).some(k => !['id', 'type', 'settings'].includes(k))) return false;
  const {name, ...source} = widget.settings;
  if (!matchesLightProfile(source, caps)) return false;
  try { text(name, caps.limits.string_bytes); return true; } catch { return false; }
}
const lightPlacements = document => document.rooms.flatMap(room => room.widgets.filter(widget => widget.type === 'light')
  .map(widget => [room, widget]));
function lightPolicy(lights, caps) {
  const profiles = new Map(), rooms = new Map();
  for (const [room, widget] of lights) {
    if ((room.kind || 'room') !== 'room' || !editableLight(widget, caps)) return false;
    const {entity} = widget.settings;
    const profile = lightProfile(widget.settings);
    const known = profiles.get(entity);
    if (known && known.some((value, index) => value !== profile[index])) return false;
    profiles.set(entity, profile);
    if (!rooms.has(room.id)) rooms.set(room.id, new Set());
    const used = rooms.get(room.id);
    if (used.has(entity)) return false;
    used.add(entity);
  }
  const inventory = jsonLightInventory(caps);
  if (inventory) return profiles.size <= inventory.max_sources;
  return lights.length <= 1 || (supportsMixedLights(caps) && profiles.size === 2 && profiles.has(readOnlyLight(caps).entity));
}
export function lightSourceFits(document, caps, target, source, previous = null) {
  if (!source || !target || target.kind === 'actions' || !matchesLightProfile(source, caps) ||
      target.widgets.some(w => w !== previous && w.settings.entity === source.entity)) return false;
  const lights = lightPlacements(document).filter(([, widget]) => widget !== previous);
  return lightPolicy([...lights, [target, {type:'light', settings:{...source, name:'Light'}}]], caps);
}
export function lightAddition(document, target, caps) {
  const compiled = readOnlyLight(caps);
  const inventory = jsonLightInventory(caps);
  if ((!compiled && !inventory) || !target || target.kind === 'actions') return null;
  const lights = lightPlacements(document);
  if (inventory) {
    if (!lightPolicy(lights, caps)) return null;
    if (new Set(lights.map(([, widget]) => widget.settings.entity)).size < inventory.max_sources) return {source:null};
    for (const [, widget] of lights) {
      const {name, ...source} = widget.settings;
      if (lightSourceFits(document, caps, target, source)) return {source};
    }
    return null;
  }
  if (!lights.length) return {source:compiled};
  if (!supportsMixedLights(caps) || !lightPolicy(lights, caps)) return null;
  for (const {name, ...source} of [compiled, ...lights.map(([, widget]) => widget.settings)]) {
    if (lightSourceFits(document, caps, target, source)) return {source};
  }
  // The second source is not known yet. Let the existing catalog select it.
  if (lights.length === 1 && lights[0][1].settings.entity === compiled.entity) return {source:null};
  return null;
}
function climatePolicy(document, caps) {
  const units = new Map();
  for (const room of document.rooms) {
    const local = new Set();
    for (const widget of room.widgets) {
      if (widget.type !== 'climate') continue;
      if (room.kind === 'actions' || !editableReading(widget, caps)) return false;
      const {entity, unit = '\u00b0C'} = widget.settings;
      if (local.has(entity) || (units.has(entity) && units.get(entity) !== unit)) return false;
      local.add(entity); units.set(entity, unit);
    }
  }
  return units.size > 0;
}
export function supportsAppliance(kind, caps) {
  const limits = caps?.validation?.json_appliances;
  return APPLIANCES.includes(kind) && caps?.features?.includes(APPLIANCE_READBACK) &&
    Number.isInteger(limits?.max_humidifiers) && limits.max_humidifiers >= 1 && limits.max_humidifiers <= 2 &&
    limits.max_sockets === 1;
}
function applianceSettings(settings, kind, caps) {
  if (!supportsAppliance(kind, caps)) fail('capability');
  const object = (v, keys) => {
    if (!v || typeof v !== 'object' || Array.isArray(v) || Object.keys(v).some(k => !keys.includes(k))) fail('appliance_fields');
  };
  const limit = caps.limits.string_bytes;
  const entity = (value, pattern = /^[a-z_][a-z0-9_]*\.[a-z0-9_]+$/) => {
    if (typeof value !== 'string' || value.length > 127 || /[\r\n]/.test(value) || !pattern.test(value)) fail('entity');
  };
  const ranged = (value, min, max) => {
    if (!Number.isInteger(value) || value < min || value > max) fail('appliance_fields');
  };
  object(settings, ['entity', 'name', kind, ...(kind === 'socket' ? ['widget'] : [])]);
  text(settings.name, limit);
  entity(settings.entity, kind === 'socket' ? /^switch\.[a-z0-9_]+$/ : /^humidifier\.[a-z0-9_]+$/);
  const profile = Object.hasOwn(settings, kind) ? settings[kind] : {};
  if (kind === 'humidifier') {
    object(profile, ['humidity_min', 'humidity_max', 'humidity_step', 'modes', 'card_modes',
      'water_entity', 'water_attribute', 'water_low', 'water_normal', 'water_full', 'extras']);
    const {humidity_min = 0, humidity_max = 100, humidity_step = 5, water_entity = '',
      water_attribute = '', water_low = 0, water_normal = 1, water_full = 2, modes = [], extras = []} = profile;
    ranged(humidity_min, 0, 99); ranged(humidity_max, humidity_min + 1, 100);
    ranged(humidity_step, 1, humidity_max - humidity_min);
    for (const value of [water_low, water_normal, water_full]) ranged(value, -2147483648, 2147483647);
    if (new Set([water_low, water_normal, water_full]).size !== 3) fail('appliance_fields');
    if (water_entity !== '') entity(water_entity, /^sensor\.[a-z0-9_]+$/);
    text(water_attribute, limit, true);
    if (!water_entity && water_attribute) fail('appliance_fields');
    if (!Array.isArray(modes) || modes.length > 7 || !Array.isArray(extras) || extras.length > 8) fail('appliance_fields');
    const values = new Set(), labels = new Set(), sources = new Set();
    for (const mode of modes) {
      object(mode, ['label', 'value']);
      text(mode.label, limit); text(mode.value, Math.min(127, limit));
      if (mode.value.toLowerCase() === 'off' || values.has(mode.value) || labels.has(mode.label)) fail('appliance_fields');
      values.add(mode.value); labels.add(mode.label);
    }
    const quick = profile.card_modes === undefined ? [...values] : profile.card_modes;
    if (!Array.isArray(quick) || new Set(quick).size !== quick.length || quick.some(mode => !values.has(mode))) fail('appliance_fields');
    for (const extra of extras) {
      object(extra, ['entity', 'name', 'attribute', 'unit']);
      entity(extra.entity, /^(sensor|binary_sensor|switch)\.[a-z0-9_]+$/);
      text(extra.name, limit); text(extra.attribute ?? '', limit, true); text(extra.unit ?? '', limit, true);
      const key = JSON.stringify([extra.entity, extra.attribute || '']);
      if ((extra.entity.startsWith('switch.') && extra.attribute) || sources.has(key)) fail('appliance_fields');
      sources.add(key);
    }
  } else {
    object(profile, [...Object.keys(SOCKET_UNITS), 'sensors']);
    const extras = Object.hasOwn(profile, 'sensors') ? profile.sensors : [];
    if (settings.widget !== 'socket' || !Array.isArray(extras) || extras.length > 12) fail('appliance_fields');
    const metric = (v, unit) => {
      object(v, ['entity', 'name', 'kind', 'attribute', 'unit', 'scale', 'precision']);
      entity(v.entity); text(v.name, limit); text(v.attribute ?? '', limit, true); text(v.unit ?? '', limit, true);
      if (unit && (v.unit !== unit || v.kind !== 'numeric')) fail('appliance_fields');
      if (v.kind === 'numeric') {
        const scale = Math.fround(Number(v.scale));
        if ((!v.attribute && !v.entity.startsWith('sensor.')) ||
            typeof v.scale !== 'string' || v.scale.length > 64 ||
            !/^(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?$/.test(v.scale) || !Number.isFinite(scale) || scale < 2 ** -126) fail('appliance_fields');
        ranged(v.precision, 0, 6);
      } else if (!['binary', 'text'].includes(v.kind) || 'scale' in v || 'precision' in v || v.unit) fail('appliance_fields');
    };
    for (const [key, unit] of Object.entries(SOCKET_UNITS)) if (Object.hasOwn(profile, key)) metric(profile[key], unit);
    for (const reading of extras) metric(reading);
  }
}
export function editableAppliance(widget, caps) {
  if (!widget || Object.keys(widget).some(k => !['id', 'type', 'settings'].includes(k))) return false;
  try { applianceSettings(widget.settings, widget.type, caps); return true; } catch { return false; }
}
function appliancePolicy(document, caps) {
  const bindings = {humidifier:new Map(), socket:new Map()};
  const sorted = (_, value) => value && typeof value === 'object' && !Array.isArray(value) ?
    Object.fromEntries(Object.keys(value).sort().map(k => [k, value[k]])) : value;
  for (const room of document.rooms) {
    const local = new Set();
    for (const widget of room.widgets) {
      if (!APPLIANCES.includes(widget.type)) continue;
      if (room.kind === 'actions' || !editableAppliance(widget, caps)) return false;
      const {name, ...settings} = widget.settings, {entity} = settings;
      const signature = JSON.stringify(settings, sorted), profiles = bindings[widget.type];
      if (local.has(entity) || (profiles.has(entity) && profiles.get(entity) !== signature)) return false;
      local.add(entity); profiles.set(entity, signature);
    }
  }
  const limits = caps.validation.json_appliances || {};
  return APPLIANCES.every(k => !bindings[k].size || bindings[k].size <= limits['max_' + k + 's']);
}
function nativeBindings(doc) {
  const keys = new Set();
  const add = (entity, attribute = '') => { if (entity) keys.add(JSON.stringify([entity, attribute])); };
  for (const {widgets} of doc.rooms) for (const {type, settings:s} of widgets) {
    add(s.entity);
    if (type === 'humidifier') {
      const h = s.humidifier || {};
      add(s.entity, 'current_humidity'); add(s.entity, 'humidity');
      if (h.modes?.length) add(s.entity, 'mode');
      add(h.water_entity, h.water_attribute);
      for (const e of h.extras || []) add(e.entity, e.attribute);
    } else if (type === 'socket') {
      const p = s.socket || {};
      for (const e of [...Object.keys(SOCKET_UNITS).filter(k => Object.hasOwn(p, k)).map(k => p[k]), ...(p.sensors || [])])
        add(e.entity, e.attribute);
    }
  }
  return keys.size;
}
export function supportsDraftWrite(document, caps) {
  const lights = lightPlacements(document);
  if (!document.requires.every(feature => feature === 'widget.light' || feature === 'widget.climate' ||
      APPLIANCES.some(k => feature === 'widget.' + k && supportsAppliance(k, caps)) ||
      (feature !== CLIMATE_READBACK && feature !== APPLIANCE_READBACK && !LIGHT_CAPABILITIES.includes(feature) && caps.features.includes(feature)))) return false;
  if (APPLIANCES.some(k => document.rooms.some(r => r.widgets.some(w => w.type === k)) !==
      document.requires.includes('widget.' + k)) || !appliancePolicy(document, caps)) return false;
  const hasClimate = document.rooms.some(room => room.widgets.some(widget => widget.type === 'climate'));
  if (hasClimate !== document.requires.includes('widget.climate') || (hasClimate && !climatePolicy(document, caps))) return false;
  const requiresLight = document.requires.includes('widget.light');
  if (!requiresLight) return lights.length === 0;
  return (caps.features.includes(LIGHT_CAPABILITIES[0]) || !!jsonLightInventory(caps)) &&
    lights.length > 0 && lightPolicy(lights, caps);
}
function knownGroups(room, caps) {
  for (const [id, group] of Object.entries(room.groups)) {
    feature(caps, 'sensor-groups.v1');
    if (!ID.test(id) || !group || Array.isArray(group) || Object.keys(group).some(k => k !== 'name') ||
        !room.widgets.some(w => w.type === 'sensor' && w.settings.group === id)) fail('opaque_room');
    if (Object.hasOwn(group, 'name')) text(group.name, caps.limits.string_bytes);
  }
}
export function editableRoom(room, caps) {
  try { knownRoom(room, caps); return true; } catch { return false; }
}
function actionSettings(settings, caps) {
  if (!settings || Object.keys(settings).some(k => !ACTION_FIELDS.has(k))) fail('action_fields');
  text(settings.name, caps.limits.string_bytes);
  if (!ENTITY.test(settings.entity) || settings.entity.length > 127) fail('entity');
  if (!caps.validation.action_icons.includes(settings.icon) || !caps.validation.interactions.includes(settings.interaction) ||
      typeof settings.enabled !== 'boolean') fail('action_fields');
  if (Object.hasOwn(settings, 'allow_stop')) {
    feature(caps, 'script-controls.v1');
    if (!settings.entity.startsWith('script.') || typeof settings.allow_stop !== 'boolean') fail('action_fields');
  }
}
function knownRoom(room, caps) {
  if (!['room', 'actions'].includes(room.kind || 'room') ||
      Object.keys(room).some(k => !['id', 'name', 'kind', 'groups', 'widgets'].includes(k)) ||
      room.widgets.some(w => !editableAction(w, caps) && !editableReading(w, caps) && !editableLight(w, caps) && !editableAppliance(w, caps))) fail('opaque_room');
  knownGroups(room, caps);
  if (room.kind === 'actions' && (Object.keys(room.groups).length || room.widgets.some(w => w.type !== 'action'))) fail('opaque_room');
}
// This is a logical fit guard, parity-tested against Python planning and native
// decoding. It never substitutes a browser layout for the shared LVGL renderer.
export function roomPlan(document, room, caps) {
  if (!editableRoom(room, caps)) return null;
  const s = document.style.layout;
  const capacity = actionCapacity(document);
  const available = 480 - 2 * s.page_padding - s.header_height - s.nav_button_height -
    2 * s.control_row_padding - s.page_gap - s.navigation_gap;
  if (room.kind === 'actions') return {available, height:0, capacity,
    pages:Math.max(1, Math.ceil(room.widgets.length / (capacity || 1)))};
  const keys = ['sensor_group_columns', 'sensor_group_height', 'entity_card_height', 'sensor_icon_size',
    'sensor_value_gap', 'normal_text_height', 'small_text_height', 'control_gap', 'sensor_group_padding'];
  if (room.widgets.some(widget => widget.type === 'climate')) keys.push('climate_card_height');
  if (room.widgets.some(widget => widget.type === 'humidifier')) {
    keys.push('humidifier_card_height', 'humidifier_mode_columns', 'device_card_control_height', 'humidifier_row_gap');
    if (s.humidifier_mode_columns < 1 || s.humidifier_mode_columns > 4) fail('geometry');
  }
  if (keys.some(k => !Number.isInteger(s[k]) || s[k] < 0 || s[k] > 4096) ||
      s.sensor_group_columns < 1 || s.sensor_group_columns > 6) fail('geometry');
  const heights = [], consumed = new Set();
  for (let i = 0; i < room.widgets.length; i++) {
    if (consumed.has(i)) continue;
    const widget = room.widgets[i];
    if (widget.type === 'sensor' && widget.settings.group) {
      const id = widget.settings.group, named = Object.hasOwn(room.groups, id) && !!room.groups[id].name;
      const members = room.widgets.map((w, index) => w.type === 'sensor' && w.settings.group === id ? index : -1).filter(index => index >= 0);
      const columns = named ? Math.min(2, s.sensor_group_columns) : s.sensor_group_columns;
      for (let start = 0; start < members.length; start += columns) {
        const n = Math.min(columns, members.length - start);
        const minimum = n * (s.sensor_icon_size + s.sensor_value_gap + Math.floor((n > 3 ? s.small_text_height : s.normal_text_height) / 2)) + n - 1 +
          (2 * n - 2 + Number(named)) * s.control_gap + (named ? 2 * s.normal_text_height : 0);
        if (minimum > 320 - 2 * (s.page_padding + s.sensor_group_padding)) fail('geometry');
        heights.push(s.sensor_group_height);
      }
      members.forEach(index => consumed.add(index));
    } else if (compact(widget)) {
      let count = 1;
      while (count < s.light_tile_columns && compact(room.widgets[i + count])) count++;
      for (let offset = 1; offset < count; offset++) consumed.add(i + offset);
      heights.push(s.light_card_height);
    } else if (widget.type === 'humidifier') {
      const h = widget.settings.humidifier || {};
      const quick = h.card_modes?.length ?? h.modes?.length ?? 0;
      heights.push(s.humidifier_card_height + Math.floor(quick / s.humidifier_mode_columns) *
        (s.device_card_control_height + s.humidifier_row_gap));
    } else heights.push(widget.type === 'climate' ? s.climate_card_height : s.entity_card_height);
  }
  return {available, height:heights.reduce((n, h) => n + h, 0) + Math.max(0, heights.length - 1) * s.card_gap, pages:1, capacity};
}
function pruneGroup(room, id) {
  if (id && !room.widgets.some(w => w.type === 'sensor' && w.settings.group === id)) delete room.groups[id];
}
export function assertDraftBudget(doc, caps) {
  if (doc.rooms.length < 1 || doc.rooms.length > caps.limits.rooms) fail('room_limit');
  const count = doc.rooms.reduce((n, r) => n + r.widgets.length, 0) + (doc.views || []).reduce((n, v) => n + v.definition.widgets.length, 0);
  if (count > caps.limits.widgets) fail('widget_limit');
  const capacity = actionCapacity(doc);
  let pages = 0;
  for (const room of doc.rooms) {
    const plan = roomPlan(doc, room, caps);
    if (!plan) { pages++; continue; }
    if (!capacity && room.widgets.some(compact)) fail('geometry');
    if (room.kind !== 'actions' && plan.height > plan.available) fail('room_full');
    pages += plan.pages;
  }
  if (pages > caps.limits.room_pages) fail('page_limit');
  if (doc.rooms.every(r => editableRoom(r, caps)) && Number.isInteger(caps.limits.entity_bindings) &&
      nativeBindings(doc) > caps.limits.entity_bindings) fail('binding_limit');
  if (new TextEncoder().encode(JSON.stringify(doc)).length > caps.limits.document_bytes) fail('byte_limit');
}

export function editDraft(document, operation, caps) {
  const doc = structuredClone(document);
  const room = doc.rooms.find(r => r.id === operation.room);
  if (operation.type !== 'add_room' && !room) fail('missing');
  switch (operation.type) {
    case 'add_room': {
      if (!ID.test(operation.id) || doc.rooms.some(r => r.id === operation.id)) fail('identity');
      text(operation.name, caps.limits.string_bytes);
      if (!['room', 'actions'].includes(operation.kind)) fail('capability');
      feature(caps, operation.kind === 'actions' ? 'action-pages.v1' : 'rooms.v1');
      doc.rooms.push({id:operation.id, name:operation.name, ...(operation.kind === 'actions' ? {kind:'actions'} : {}), groups:{}, widgets:[]});
      break;
    }
    case 'room_settings':
      text(operation.name, caps.limits.string_bytes);
      if ((room.kind || 'room') !== operation.kind) {
        knownRoom(room, caps);
        if (!['room', 'actions'].includes(operation.kind)) fail('capability');
        feature(caps, operation.kind === 'actions' ? 'action-pages.v1' : 'rooms.v1');
        if (operation.kind === 'actions' && room.widgets.some(w => w.type !== 'action')) fail('sensor_page');
        if (operation.kind === 'actions') room.kind = 'actions'; else delete room.kind;
      }
      room.name = operation.name;
      break;
    case 'move_room': {
      const index = doc.rooms.indexOf(room);
      move(doc.rooms, index, index + operation.offset);
      break;
    }
    case 'delete_room':
      knownRoom(room, caps);
      if (doc.attention?.sources?.some(s => s.room === room.id)) fail('referenced_room');
      doc.rooms.splice(doc.rooms.indexOf(room), 1);
      break;
    case 'move_action':
    case 'delete_action': {
      const index = room.widgets.findIndex(w => w.id === operation.id);
      if (index < 0 || !editableAction(room.widgets[index], caps)) fail('opaque_action');
      if (operation.type === 'move_action') move(room.widgets, index, index + operation.offset);
      else room.widgets.splice(index, 1);
      break;
    }
    case 'put_action': {
      feature(caps, 'widget.action');
      actionSettings(operation.settings, caps);
      const previous = operation.previous ? room.widgets.find(w => w.id === operation.previous) : null;
      if (operation.previous && !editableAction(previous, caps)) fail('opaque_action');
      const target = doc.rooms.find(r => r.id === operation.target);
      if (!target) fail('missing');
      knownRoom(target, caps);
      const id = previous?.id || operation.id;
      if (!ID.test(id)) fail('identity');
      if (target.widgets.some(w => w !== previous && (w.id === id || w.settings.entity === operation.settings.entity))) fail('duplicate');
      const widget = previous ? structuredClone(previous) : {id, type:'action'};
      widget.settings = structuredClone(operation.settings);
      const oldIndex = previous ? room.widgets.indexOf(previous) : -1;
      if (previous) room.widgets.splice(oldIndex, 1);
      if (previous && target === room) target.widgets.splice(oldIndex, 0, widget); else target.widgets.push(widget);
      break;
    }
    case 'move_sensor':
    case 'delete_sensor':
    case 'move_status':
    case 'delete_status':
    case 'move_climate':
    case 'delete_climate':
    case 'move_humidifier':
    case 'delete_humidifier':
    case 'move_socket':
    case 'delete_socket':
    case 'move_light':
    case 'delete_light': {
      const [verb, kind] = operation.type.split('_');
      const index = room.widgets.findIndex(w => w.id === operation.id);
      if (room.widgets[index]?.type !== kind ||
          !(kind === 'light' ? editableLight(room.widgets[index], caps) : APPLIANCES.includes(kind) ?
            editableAppliance(room.widgets[index], caps) : editableReading(room.widgets[index], caps))) fail('opaque_sensor');
      knownRoom(room, caps);
      const group = room.widgets[index].settings.group;
      if (verb === 'move') move(room.widgets, index, index + operation.offset);
      else { room.widgets.splice(index, 1); pruneGroup(room, group); }
      break;
    }
    case 'put_light': {
      if ((!readOnlyLight(caps) && !jsonLightInventory(caps)) ||
          (operation.source !== undefined && !supportsRuntimeLightSource(caps))) fail('capability');
      text(operation.name, caps.limits.string_bytes);
      knownRoom(room, caps);
      const previous = operation.previous ? room.widgets.find(w => w.id === operation.previous) : null;
      if (operation.previous && !editableLight(previous, caps)) fail('opaque_sensor');
      const {name, ...profile} = operation.source ?? previous?.settings ?? readOnlyLight(caps) ?? {};
      if (!matchesLightProfile(profile, caps)) fail('capability');
      const target = doc.rooms.find(r => r.id === operation.target);
      if (!target) fail('missing');
      knownRoom(target, caps);
      if (target.kind === 'actions') fail('sensor_page');
      const id = previous?.id || operation.id;
      if (!ID.test(id)) fail('identity');
      if (target.widgets.some(w => w !== previous && w.id === id) || !lightSourceFits(doc, caps, target, profile, previous)) fail('duplicate');
      const widget = {id, type:'light', settings:{name:operation.name, ...profile}};
      if (previous && target === room) room.widgets.splice(room.widgets.indexOf(previous), 1, widget);
      else {
        if (previous) room.widgets.splice(room.widgets.indexOf(previous), 1);
        target.widgets.push(widget);
      }
      break;
    }
    case 'put_sensor':
    case 'put_status':
    case 'put_humidifier':
    case 'put_socket':
    case 'put_climate': {
      const kind = operation.type.slice(4);
      const appliance = APPLIANCES.includes(kind);
      if (appliance) applianceSettings(operation.settings, kind, caps);
      else readingSettings(operation.settings, caps, kind);
      knownRoom(room, caps);
      const previous = operation.previous ? room.widgets.find(w => w.id === operation.previous) : null;
      if (operation.previous && (previous?.type !== kind || !(appliance ?
          editableAppliance(previous, caps) : editableReading(previous, caps)))) fail('opaque_sensor');
      const target = doc.rooms.find(r => r.id === operation.target);
      if (!target) fail('missing');
      knownRoom(target, caps);
      if (target.kind === 'actions') fail('sensor_page');
      const id = previous?.id || operation.id;
      if (!ID.test(id)) fail('identity');
      if (target.widgets.some(w => w !== previous && (w.id === id || w.settings.entity === operation.settings.entity))) fail('duplicate');
      const group = operation.settings.group;
      if (Object.hasOwn(operation, 'group_name')) {
        if (!group) fail('group');
        text(operation.group_name, caps.limits.string_bytes, true);
      }
      const definition = group ? structuredClone(Object.hasOwn(target.groups, group) ? target.groups[group] :
        Object.hasOwn(room.groups, group) ? room.groups[group] : {}) : null;
      if (definition && Object.hasOwn(operation, 'group_name')) {
        if (operation.group_name) definition.name = operation.group_name; else delete definition.name;
      }
      const oldIndex = previous ? room.widgets.indexOf(previous) : -1;
      if (previous) { room.widgets.splice(oldIndex, 1); pruneGroup(room, previous.settings.group); }
      if (group) Object.defineProperty(target.groups, group, {value:definition, enumerable:true, writable:true, configurable:true});
      const widget = {id, type:kind, settings:structuredClone(operation.settings)};
      if (previous && target === room) target.widgets.splice(oldIndex, 0, widget); else target.widgets.push(widget);
      if (kind === 'climate' && !climatePolicy(doc, caps)) fail('climate_unit');
      if (appliance && !appliancePolicy(doc, caps)) fail('appliance_limit');
      break;
    }
    default: fail('operation');
  }
  if (supportsMixedLights(caps) && ['delete_light', 'delete_room'].includes(operation.type) &&
      lightPolicy(lightPlacements(document), caps) && !lightPolicy(lightPlacements(doc), caps)) fail('duplicate');
  const result = normalizedDraft(doc);
  assertDraftBudget(result, caps);
  return result;
}
