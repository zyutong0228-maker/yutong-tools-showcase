import fs from 'fs/promises';
import path from 'path';
import { Store } from '@/types/store';

export async function loadStores(): Promise<Store[]> {
  const filePath = path.join(process.cwd(), 'data', 'stores.json');
  const content = await fs.readFile(filePath, 'utf-8');
  const stores = JSON.parse(content) as Store[];

  if (!Array.isArray(stores) || stores.length === 0) {
    throw new Error('暂无门店数据，请先维护 data/stores.json。');
  }

  return stores;
}
