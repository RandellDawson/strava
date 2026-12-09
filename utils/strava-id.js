// Node 24 provides the original JSON number token via the reviver context.
export function parseStravaJson(text) {
  return JSON.parse(text, (key, value, context) => {
    if (['id', 'object_id', 'owner_id'].includes(key) &&
        typeof value === 'number' && !Number.isSafeInteger(value)) {
      if (!context || !/^[1-9]\d*$/.test(context.source))
        throw new Error('Invalid or imprecise Strava identifier');
      return normalizeStravaId(context.source);
    }
    return value;
  });
}

export function normalizeStravaId(value) {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0)
    return String(value);
  if (typeof value === 'string' && /^[1-9]\d*$/.test(value) &&
      value.length <= 19 && BigInt(value) <= 9223372036854775807n)
    return value;
  throw new Error('Invalid Strava identifier');
}

export function stravaId(object) {
  return normalizeStravaId(object.id_str ?? object.id);
}
