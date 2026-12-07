'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/** 旧地址：历史记录已经合并到首页的「最近」。 */
export default function Redirect() {
  const router = useRouter();
  useEffect(() => { router.replace('/'); }, [router]);
  return null;
}
