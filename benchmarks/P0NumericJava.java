// Checked reference for p0_llvm_numeric.vanta. Deliberately no guest fuel.
public class P0NumericJava {
    static volatile long sink;
    static long callSum(long n) {
        long total=0;
        for(long i=0;i<n;i=Math.addExact(i,1)) {
            long x=Math.addExact(Math.multiplyExact(i,3),7)%257;
            total=Math.addExact(total,x);
        }
        return total;
    }
    static double floatFold(long n) {
        double total=0;
        for(long i=0;i<n;i=Math.addExact(i,1)) {
            double x=total+(double)i/3.0;
            if(!Double.isFinite(x)) throw new ArithmeticException();
            total=x*0.25;
            if(!Double.isFinite(total)) throw new ArithmeticException();
        }
        return total;
    }
    public static void main(String[] args) {
        long n=Long.parseLong(args[0]);
        int warm=100;
        for(int i=0;i<warm;i++) {
            sink=callSum(n+(i%5)) ^ Double.doubleToRawLongBits(floatFold(n+(i%5)));
        }
        long integerExpected=callSum(n);
        long floatExpected=Double.doubleToRawLongBits(floatFold(n));
        System.out.printf(java.util.Locale.ROOT, "%d %016x%n",integerExpected,floatExpected);
        for(int i=0;i<9;i++) {
            long start=System.nanoTime();
            long a=callSum(n);
            long elapsed=System.nanoTime()-start;
            sink=a;
            if(a!=integerExpected)throw new AssertionError();
            long startFloat=System.nanoTime();
            long b=Double.doubleToRawLongBits(floatFold(n));
            long elapsedFloat=System.nanoTime()-startFloat;
            sink=b;
            if(b!=floatExpected)throw new AssertionError();
            System.out.printf(java.util.Locale.ROOT,"%d %d%n",elapsed,elapsedFloat);
        }
    }
}
