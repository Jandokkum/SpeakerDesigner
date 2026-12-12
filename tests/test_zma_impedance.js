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

const normalizeStart = html.indexOf('function normalizeProjectState(');
const normalizeEnd = html.indexOf('function saveCurrentState()', normalizeStart);
assert(normalizeStart >= 0 && normalizeEnd > normalizeStart, 'project state normalizer must exist');
const normalizeSource = html.slice(normalizeStart, normalizeEnd);
const normalizeContext = {};
vm.runInNewContext(normalizeSource + '; this.normalizeProjectState = normalizeProjectState;', normalizeContext);
const project = {
  drivers: [{id:'seas-p14',name:'SEAS P14RC'}],
  box: {type:'sealed'},
  filter: {type:'passive'},
  measurements: {'seas-p14':[{f:100,spl:82,phase:0}]},
  measurementSources: {'seas-p14':{format:'FRD',source_url:'https://example.test/p14.frd',point_count:1}},
  impedanceMeasurements: {'seas-p14':[{f:100,ohms:8,phase:0}]},
  impedanceSources: {'seas-p14':{format:'ZMA',source_url:'https://example.test/p14.zma',point_count:1}}
};
const normalized = normalizeContext.normalizeProjectState(project);
const restored = JSON.parse(JSON.stringify(normalized));
assert.deepStrictEqual(restored.measurements['seas-p14'], project.measurements['seas-p14'], 'FRD data must survive project JSON roundtrip');
assert.deepStrictEqual(restored.measurementSources['seas-p14'], project.measurementSources['seas-p14'], 'FRD provenance must survive project JSON roundtrip');
assert.deepStrictEqual(restored.impedanceMeasurements['seas-p14'], project.impedanceMeasurements['seas-p14'], 'ZMA data must survive project JSON roundtrip');
assert.deepStrictEqual(restored.impedanceSources['seas-p14'], project.impedanceSources['seas-p14'], 'ZMA provenance must survive project JSON roundtrip');
const legacy = normalizeContext.normalizeProjectState({drivers:[{id:'old'}],box:{},filter:{}});
assert.deepStrictEqual(JSON.parse(JSON.stringify(legacy.measurementSources)), {}, 'legacy projects must gain empty FRD source metadata');
assert.deepStrictEqual(JSON.parse(JSON.stringify(legacy.impedanceMeasurements)), {}, 'legacy projects must gain empty ZMA data');
console.log('FRD/ZMA project persistence checks passed');

const projectFnsStart = html.indexOf('function saveProject()');
const projectFnsEnd = html.indexOf('function importCSV()', projectFnsStart);
assert(projectFnsStart >= 0 && projectFnsEnd > projectFnsStart, 'project save/load functions must exist');
const projectFns = html.slice(projectFnsStart, projectFnsEnd);
const store = {};
const fakeWindow = {};
const storageContext = {
  state: project,
  activeDriver: 0,
  localStorage: {
    getItem: key => Object.prototype.hasOwnProperty.call(store,key) ? store[key] : null,
    setItem: (key,value) => { store[key] = String(value); }
  },
  window: fakeWindow,
  prompt: () => 'FRD-ZMA integration test',
  alert: () => {},
  readFixed: () => {},
  renderProjects: () => {},
  renderAll: () => {},
  normalizeProjectState: normalizeContext.normalizeProjectState
};
vm.runInNewContext(projectFns + '; this.saveProject=saveProject; this.loadProject=loadProject;', storageContext);
storageContext.saveProject();
const savedProjects = JSON.parse(store.speakerDesignerProjects);
assert.strictEqual(savedProjects.length,1,'one project must be saved');
storageContext.state = {drivers:[],box:{},filter:{}};
storageContext.loadProject(0);
assert.strictEqual(storageContext.state.measurements['seas-p14'][0].spl,82,'FRD must survive save and reopen');
assert.strictEqual(storageContext.state.impedanceMeasurements['seas-p14'][0].ohms,8,'ZMA must survive save and reopen');
assert.strictEqual(storageContext.state.measurementSources['seas-p14'].format,'FRD','FRD provenance must survive save and reopen');
assert.strictEqual(storageContext.state.impedanceSources['seas-p14'].format,'ZMA','ZMA provenance must survive save and reopen');
console.log('FRD/ZMA save-project and reopen integration checks passed');
