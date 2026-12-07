'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/** 旧地址：关于页已经合并到设置页底部。 */
export default function Redirect() {
  const router = useRouter();
  useEffect(() => { router.replace('/settings#about'); }, [router]);
  return null;
}
