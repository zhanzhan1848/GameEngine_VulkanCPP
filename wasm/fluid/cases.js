// Stable case indices match the native gallery bridge.
const stagedPlumeCamera = {pitch: .22, distance: 6.9, targetY: 1.88};
export const samples = [
  {key: 'water', name: '水滴撞击', end: 3.2, recording: './water-reference.mp4'},
  {key: 'explosion', name: '蘑菇烟云', volume: true, end: 4.2, recording: './explosion-reference.mp4'},
  {key: 'floating-sphere', name: '水与浮球', end: Infinity},
  {key: 'fountain', name: '循环喷泉', end: Infinity},
  {key: 'ocean', name: '风浪海面', end: Infinity},
  {key: 'dam-break', name: '溃坝冲流', end: 3.2},
  {key: 'trail-burst', name: '烟迹爆发', volume: true, camera: stagedPlumeCamera, end: 4.2, recording: './trail-burst-reference.mp4'},
  {key: 'cluster-bloom', name: '连环烟团', volume: true, camera: stagedPlumeCamera, end: 4.2, recording: './cluster-bloom-reference.mp4'}
];

export function initialCase(search) {
    const key = new URLSearchParams(search).get('case');
    return Math.max(0, samples.findIndex(sample => sample.key === key));
}
