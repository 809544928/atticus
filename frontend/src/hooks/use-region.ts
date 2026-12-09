import { ref } from 'vue';

const REGION_STORAGE_KEY = 'atticus-region';

// 从 localStorage 读取持久化的 region，默认 'cn'
const storedRegion = localStorage.getItem(REGION_STORAGE_KEY) || 'cn';

// 共享的 region 状态
export const currentRegion = ref(storedRegion);

export const setRegion = (region: string) => {
  localStorage.setItem(REGION_STORAGE_KEY, region);
  currentRegion.value = region;
};

export const getRegion = () => currentRegion.value;
