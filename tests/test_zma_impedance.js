const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const html = fs.readFileSync('index.html', 'utf8');
const start = html.indexOf('function impedanceMeasurementAt(');
const end = html.indexOf('function excursion(f,c)', start);
assert(start >= 0 && end > start, 'ZMA impedance functions must exist');
const source = html.slice(start, end);
const context = {};
context.state = {
  impedanceMeasurements: {
    driver: [
      {f:100, ohms:10, phase:0},
      {f:1000, ohms:20, phase:90}
    ]
  }
};
vm.runInNewContext(
  source + '; this.impedanceMeasurementAt = impedanceMeasurementAt; this.impedance = impedance;',
  context
);
const interpolate = context.impedanceMeasurementAt;
const impedance = context.impedance;
const measured = [
  {f:100, ohms:10, phase:0},
  {f:1000, ohms:20, phase:90}
];
const low = interpolate(measured, 100);
assert(Math.abs(low[0]-10)<1e-9 && Math.abs(low[1])<1e-9, 'first point must be exact');
const high = interpolate(measured, 1000);
assert(Math.abs(high[0])<1e-9 && Math.abs(high[1]-20)<1e-9, 'last point must be exact');
const middle = interpolate(measured, Math.sqrt(100*1000));
assert(Math.abs(middle[0]-5)<1e-8 && Math.abs(middle[1]-10)<1e-8, 'log-frequency interpolation must interpolate complex Z');
assert.strictEqual(interpolate([], 500), null, 'empty measurement must return null');
assert.strictEqual(interpolate(measured, 50), null, 'below-range frequency must not be extrapolated');
assert.strictEqual(interpolate(measured, 2000), null, 'above-range frequency must not be extrapolated');
const fromZma = impedance({id:'driver', re:6, le:0.4}, 100);
assert(Math.abs(fromZma[0]-10)<1e-9 && Math.abs(fromZma[1])<1e-9, 'impedance() must prefer measured ZMA over Re/Le estimate');
context.state.impedanceMeasurements = {};
const fallback = impedance({id:'driver', re:6, le:0.4}, 100);
assert(Math.abs(fallback[0]-6)<1e-9 && Math.abs(fallback[1]-2*Math.PI*100*0.0004)<1e-9, 'impedance() must fall back to Re/Le when ZMA is absent');
console.log('ZMA complex interpolation and impedance selection checks passed');
